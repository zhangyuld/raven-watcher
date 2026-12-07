<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { getModelInputs } from '@/api/chat'
import type { ModelInputEntry, ModelInputRequest } from '@/types/chat'

/** Identify the displayed reply and its saved number of calls. */
const props = defineProps<{ messageId: string; count?: number }>()
const visible = ref(false)
const loading = ref(false)
const error = ref('')
const requests = ref<ModelInputRequest[]>([])
let pending: AbortController | undefined

const stages: Record<ModelInputRequest['stage'], string> = {
  intent: '意图判断', reply: '回答请求', tool: '工具执行后', image: '生成图片',
}
const roles: Record<string, string> = {
  user: '用户', assistant: '助手', tool: '工具结果', tool_call: '工具调用',
  reasoning: '推理上下文', provider: '供应商上下文',
}
const calls = computed(() => {
  const earlierSystems = new Map<string, number>()
  return requests.value.map((request, index) => {
    const system: ModelInputEntry[] = []
    const contextEntries: ModelInputEntry[] = []
    for (const entry of request.entries) {
      if (entry.role === 'system' || entry.role === 'developer') system.push(entry)
      else contextEntries.push(entry)
    }
    const key = JSON.stringify(system)
    const sameAs = earlierSystems.get(key)
    if (system.length && sameAs === undefined) earlierSystems.set(key, index + 1)
    return { ...request, system, contextEntries, sameAs }
  })
})
const expandedIndex = computed(() => Math.max(0, requests.value.findIndex(call => call.stage === 'reply')))

/** Open the details and fetch only the selected message's input. */
async function openDetails(): Promise<void> {
  visible.value = true
  error.value = ''
  loading.value = true
  pending?.abort()
  const request = new AbortController()
  pending = request
  try {
    const result = await getModelInputs({ messageId: props.messageId, signal: request.signal })
    if (pending === request) requests.value = result
  } catch (reason) {
    if (pending === request) error.value = reason instanceof Error ? reason.message : '无法读取输入提示词'
  } finally {
    if (pending === request) {
      pending = undefined
      loading.value = false
    }
  }
}

/** Release prompt text and cancel any read when the panel closes. */
function closeDetails(): void {
  pending?.abort()
  pending = undefined
  requests.value = []
  loading.value = false
}

onBeforeUnmount(closeDetails)
</script>

<template>
  <button type="button" class="model-input-trigger" aria-haspopup="dialog" @click="openDetails">
    输入提示词<span v-if="count && count > 1"> · {{ count }} 次调用</span>
  </button>
  <el-dialog v-model="visible" title="输入提示词" width="min(840px, 92vw)" append-to-body destroy-on-close @close="closeDetails">
    <div v-if="loading" role="status">正在读取请求记录…</div>
    <div v-else-if="error" class="input-error">
      <span role="alert">{{ error }}</span>
      <el-button text type="primary" @click="openDetails">重试</el-button>
    </div>
    <div v-else-if="!calls.length" role="status">无请求记录</div>
    <div v-else class="model-input-list">
      <details v-for="(call, index) in calls" :key="index" class="model-input-call" :open="index === expandedIndex">
        <summary>第 {{ index + 1 }} 次 · {{ stages[call.stage] }} <span>{{ call.model }}</span></summary>
        <details v-if="call.context" class="model-input-section">
          <summary>历史选取 · 估算 Token</summary>
          <dl class="context-usage">
            <div><dt>历史预算</dt><dd>{{ call.context.history_budget }}</dd></div>
            <div><dt>摘要与摘录</dt><dd>{{ call.context.summary_estimated_tokens }}</dd></div>
            <div><dt>近期原文</dt><dd>{{ call.context.recent_estimated_tokens }}</dd></div>
            <div><dt>召回原文</dt><dd>{{ call.context.recall_estimated_tokens }}</dd></div>
            <div v-if="call.context.summary_through_message_id"><dt>已生成摘要截至消息</dt><dd>{{ call.context.summary_through_message_id }}</dd></div>
            <div v-if="call.context.retained_message_ids.length"><dt>近期消息 ID</dt><dd>{{ call.context.retained_message_ids.join('、') }}</dd></div>
            <div v-if="call.context.recalled_message_ids.length"><dt>召回消息 ID</dt><dd>{{ call.context.recalled_message_ids.join('、') }}</dd></div>
          </dl>
        </details>
        <details v-if="call.system.length" class="model-input-section" :open="call.sameAs === undefined">
          <summary>系统提示词<span v-if="call.sameAs"> · 与第 {{ call.sameAs }} 次相同</span></summary>
          <pre v-for="(entry, entryIndex) in call.system" :key="entryIndex">{{ entry.content }}</pre>
        </details>
        <details v-if="call.contextEntries.length" class="model-input-section" :open="!call.system.length">
          <summary>本次输入与上下文</summary>
          <div v-for="(entry, entryIndex) in call.contextEntries" :key="entryIndex" class="model-input-entry">
            <div class="model-input-role">{{ roles[entry.role] ?? entry.role }}</div>
            <pre>{{ entry.content }}</pre>
          </div>
        </details>
      </details>
    </div>
  </el-dialog>
</template>

<style scoped lang="scss">
.model-input-trigger {
  border: 0;
  padding: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  cursor: pointer;
  white-space: nowrap;
  &:hover, &:focus-visible { color: var(--el-color-primary); }
}
.input-error { display: flex; align-items: center; gap: 8px; }
.model-input-list {
  max-height: min(62vh, 640px);
  overflow: auto;
  display: grid;
  gap: 10px;
  .model-input-call { border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px; }
  summary { cursor: pointer; font-weight: 600; overflow-wrap: anywhere; }
  summary span, .model-input-role { color: var(--text-muted); font-weight: 400; }
  .model-input-section { margin: 10px 0 0 8px; }
  .model-input-entry { margin-top: 8px; }
  .context-usage {
    display: grid;
    gap: 5px;
    margin: 8px 0 0;
    > div { display: grid; grid-template-columns: minmax(8em, max-content) 1fr; gap: 10px; }
    dd { margin: 0; overflow-wrap: anywhere; }
  }
  pre {
    margin: 6px 0 0;
    padding: 10px;
    background: var(--el-fill-color-light);
    font: inherit;
    line-height: 1.6;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
}
</style>
