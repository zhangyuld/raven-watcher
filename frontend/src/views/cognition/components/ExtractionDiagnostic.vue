<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { ArrowRight } from '@element-plus/icons-vue'
import { getExtractionDiagnostic, getMessageDiagnostic, reparseExtraction } from '@/api/cognition'
import type { ExtractionDiagnostic, ExtractionDiagnosticAttempt, ExtractionDiagnosticField } from '@/types/cognition'
/** Diagnostic text is loaded only on explicit request and rendered as plain text. */
const props = defineProps<{ jobId: string; browserMessageId?: string; autoOpen?: boolean }>()
/** Notify the owning settings/chat panel after a local replay starts. */
const emit = defineEmits<{ changed: [] }>()
const panelId = useId()
/** Keep visibility independent of cached diagnostics and pending requests. */
const expanded = ref(false)
const detail = ref<ExtractionDiagnostic | null>(null)
const selectedNumber = ref(0)
const selected = computed(() => detail.value?.responses.find(item => item.number === selectedNumber.value))
const busy = ref(false)
const error = ref('')
const stageLabels: Record<ExtractionDiagnosticAttempt['stage'], string> = {
  request: '模型响应', parse: 'JSON 解析与字段校验', validation: '候选验证或保存', legacy: '历史记录',
}
const fieldLabels: Record<ExtractionDiagnosticField['status'], string> = {
  missing: '缺失', empty: '空数组', invalid: '类型错误，应为数组', array: '数组',
}
let generation = 0
watch(() => props.jobId, () => {
  generation++
  expanded.value = false
  detail.value = null
  selectedNumber.value = 0
  error.value = ''
  busy.value = false
})
onBeforeUnmount(() => { generation++ })
onMounted(() => { if (props.autoOpen) toggleDetails() })
/** Reopen the cached detail or load it on the first expansion. */
function toggleDetails(): void {
  expanded.value = !expanded.value
  if (expanded.value && !detail.value && !busy.value) void inspect()
}
/** Fetch the current job's details without changing panel visibility. */
async function inspect(): Promise<void> {
  const revision = ++generation
  busy.value = true; error.value = ''
  try {
    const value = await (props.browserMessageId
      ? getMessageDiagnostic({ messageId: props.browserMessageId, jobId: props.jobId })
      : getExtractionDiagnostic(props.jobId))
    if (revision !== generation) return
    detail.value = value
    selectedNumber.value = value.responses.at(-1)?.number ?? 0
  } catch (failure) { if (revision === generation) error.value = String(failure) }
  finally { if (revision === generation) busy.value = false }
}
/** Retry parsing the saved response without online model generation. */
async function replay(): Promise<void> {
  const revision = ++generation
  busy.value = true; error.value = ''
  try {
    await reparseExtraction(props.jobId)
    if (revision !== generation) return
    expanded.value = false
    detail.value = null
    emit('changed')
  } catch (failure) { if (revision === generation) error.value = String(failure) }
  finally { if (revision === generation) busy.value = false }
}
</script>
<template>
  <div v-if="jobId" class="extraction-diagnostic">
    <button type="button" class="diagnostic-toggle" :aria-expanded="expanded" :aria-controls="panelId" @click="toggleDetails">
      <el-icon aria-hidden="true"><ArrowRight /></el-icon>
      {{ expanded ? '收起详情' : '失败详情' }}
    </button>
    <div v-show="expanded" :id="panelId" class="diagnostic-panel" :aria-busy="busy">
      <p v-if="busy && !detail" role="status">正在读取失败详情…</p>
      <div v-if="error" class="diagnostic-error" role="alert">
        <p>{{ error }}</p>
        <el-button v-if="!detail" size="small" :disabled="busy" @click="inspect">重新加载</el-button>
      </div>
      <template v-if="detail">
        <label v-if="detail.responses.length > 1" class="diagnostic-meta">
          提取尝试
          <select v-model.number="selectedNumber">
            <option v-for="item in detail.responses" :key="item.number" :value="item.number">第 {{ item.number }} 次</option>
          </select>
        </label>
        <template v-if="selected">
          <div class="diagnostic-error">
            <p class="diagnostic-caption">{{ stageLabels[selected.stage] }}</p>
            <p class="diagnostic-issue">{{ selected.issue }}</p>
          </div>
          <div v-if="selected.finish_reason || selected.object_count !== null" class="diagnostic-meta">
            <span v-if="selected.finish_reason">结束原因 <code>{{ selected.finish_reason }}</code></span>
            <span v-if="selected.object_count !== null">JSON 对象 <code>{{ selected.object_count }}</code></span>
          </div>
          <p v-if="selected.partial">仅保留部分正文（响应未完整结束或超过 30,000 字符上限）。</p>
          <div v-if="selected.syntax">
            <p>第 {{ selected.syntax.line }} 行，第 {{ selected.syntax.column }} 列 · {{ selected.syntax.message }}</p>
            <pre tabindex="0" aria-label="JSON 错误附近片段">{{ selected.syntax.excerpt }}</pre>
          </div>
          <section class="diagnostic-body">
            <p class="diagnostic-caption">模型原始正文</p>
            <pre v-if="selected.output" :key="selected.number" tabindex="0" aria-label="模型原始正文">{{ selected.output }}</pre>
            <p v-else>本次未保存模型正文。</p>
          </section>
          <details v-if="selected.fields.length" :key="'fields-' + selected.number">
            <summary>提取字段预览</summary>
            <div v-for="field in selected.fields" :key="field.name">
              <p><code>{{ field.name }}</code> · {{ fieldLabels[field.status] }}</p>
              <pre v-if="field.value" tabindex="0" :aria-label="field.name">{{ field.value }}</pre>
            </div>
          </details>
          <details v-if="selected.parser_output !== undefined && selected.parser_output !== selected.output" :key="'parser-' + selected.number">
            <summary>查看适配后送入解析的正文</summary>
            <pre tabindex="0" aria-label="适配后的解析正文">{{ selected.parser_output || '无正文' }}</pre>
          </details>
        </template>
        <template v-else>
          <p class="diagnostic-error">{{ detail.issue }}</p>
          <p>该记录未保存原始正文，可重新提取以查看新的响应。</p>
        </template>
        <el-button v-if="!browserMessageId && detail.can_replay && selectedNumber === detail.responses.at(-1)?.number" size="small" :loading="busy" @click="replay">
          本地重新解析（不调用模型）
        </el-button>
      </template>
    </div>
  </div>
</template>
<style scoped lang="scss">
.extraction-diagnostic {
  --diagnostic-accent: #ba733b;
  min-width: 0;
  font-size: 12px;
  line-height: 1.55;
  overflow-wrap: anywhere;

  .diagnostic-toggle {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-height: 32px;
    padding: 4px 8px;
    border: 0;
    border-radius: 5px;
    background: transparent;
    color: var(--text-primary);
    font: inherit;
    font-weight: 600;
    cursor: pointer;

    &:hover { background: var(--surface-hover); }
    &[aria-expanded='true'] .el-icon { transform: rotate(90deg); }
    .el-icon { transition: transform 140ms ease; }
  }

  .diagnostic-panel {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 10px;
    margin-top: 4px;
    padding: 12px;
    border: 1px solid var(--line);
    border-radius: 8px;
    background: var(--surface-muted);
    color: var(--text-primary);

    > .el-button { justify-self: start; max-width: 100%; }
  }

  p { margin: 0; }
  code, pre { font-family: 'IBM Plex Mono', Consolas, monospace; }
  .diagnostic-meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 12px;
    color: var(--text-muted);
    code { color: var(--text-primary); }
    select {
      min-height: 28px;
      max-width: 100%;
      padding-inline: 6px;
      border: 1px solid var(--line);
      border-radius: 5px;
      background: var(--surface);
      color: var(--text-primary);
      font: inherit;
    }
  }

  .diagnostic-error {
    padding-inline-start: 9px;
    border-inline-start: 2px solid var(--diagnostic-accent);
    .el-button { margin-top: 6px; }
  }

  .diagnostic-caption { color: var(--text-muted); }
  .diagnostic-issue { font-size: 13px; font-weight: 600; }
  details {
    border-top: 1px solid var(--line);
    padding-top: 8px;
    summary { cursor: pointer; font-weight: 600; }
    &[open] > div { margin-top: 8px; }
  }

  pre {
    max-height: min(220px, 35dvh);
    margin: 4px 0 0;
    padding: 9px 10px;
    overflow: auto;
    border: 1px solid var(--line);
    border-radius: 5px;
    background: var(--surface);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }

  button:focus-visible, summary:focus-visible, pre:focus-visible {
    outline: 2px solid var(--diagnostic-accent);
    outline-offset: 2px;
  }

  @media (prefers-reduced-motion: reduce) {
    .diagnostic-toggle .el-icon { transition: none; }
  }
}
</style>
