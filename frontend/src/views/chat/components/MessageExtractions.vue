<script setup lang="ts">
import { ref, watch } from 'vue'
import { webClient } from '@/api/desktop/browser'
import ExtractionDiagnostic from '@/views/cognition/components/ExtractionDiagnostic.vue'
import { Collection } from '@element-plus/icons-vue'
import { useMessageExtractions } from '@/hooks/chat/useMessageExtractions'
import type { ExtractionResult, ExtractionJob } from '@/types/cognition'
/** Persisted assistant identity; this component does not own the answer stream. */
const props = defineProps<{ messageId: string }>()
/** Keep the message timestamp controls visible while their teleported popover is open. */
const emit = defineEmits<{ visible: [value: boolean] }>()
const visible = ref(false)
const { state, load, retry } = useMessageExtractions(() => props.messageId, visible)
watch(visible, value => emit('visible', value))
const statuses: Record<ExtractionJob['status'], string> = { pending: '等待提取', running: '提取中', completed: '已完成', failed: '提取失败', cancelled: '已停止', interrupted: '提取中断' }
/** Present validated memory/entity/relation fields as plain text. */
function resultText(item: ExtractionResult): string {
  if (item.kind === 'memory') return `${item.category} / ${item.key}：${item.content}`
  if (item.kind === 'entity') return `${item.name}（${item.entity_type}）${item.aliases.length ? ` · 别名：${item.aliases.join('、')}` : ''}`
  return `${item.subject} → ${item.predicate} → ${item.object}`
}
</script>
<template>
  <el-popover v-model:visible="visible" trigger="click" placement="top-start" :width="420" :popper-style="{ maxWidth: 'calc(100vw - 24px)', boxSizing: 'border-box' }" popper-class="message-extractions-popover">
    <template #reference><el-button class="extraction-trigger" text circle aria-label="查看提取结果" title="查看长期记忆与知识图谱提取结果"><el-icon><Collection /></el-icon></el-button></template>
    <div class="extraction-results">
      <h3>本轮提取结果</h3><el-button v-if="!webClient" size="small" :disabled="state.busy || state.data?.items.some(item => item.mode === 'memory' && ['pending','running'].includes(item.status))" @click="retry('memory')">重新提取记忆</el-button><el-button v-if="!webClient" size="small" :disabled="state.busy || state.data?.items.some(item => item.mode === 'graph' && ['pending','running'].includes(item.status))" @click="retry('graph')">重新提取图谱</el-button>
      <p class="muted">后台提取不计入回复用时。下列展示本轮提取与维护结果；自动入库可在设置中关闭。</p>
      <p v-if="state.loading" class="muted">正在读取…</p>
      <p v-if="state.error" class="error">{{ state.error }}<el-button text @click="load">重新加载</el-button></p>
      <p v-if="state.data && !state.data.items.length" class="muted">本轮没有提取任务。</p>
      <section v-for="job in state.data?.items ?? []" :key="job.mode" class="extraction-domain">
        <h4>{{ job.mode === 'memory' ? '长期记忆' : '知识图谱' }}<span>{{ statuses[job.status] }}</span></h4>
        <p v-if="job.status === 'completed'" class="muted">{{ job.admission === 'automatic' ? `自动入库：新增 ${job.summary?.added ?? 0} 条，更新 ${job.summary?.updated ?? 0} 条，复用 ${job.summary?.reused ?? 0} 条` : `新增候选 ${job.count} 条，确认后入库` }}</p>
        <p v-if="job.error" class="error">{{ job.error }}</p><ExtractionDiagnostic v-if="job.status === 'failed'" :job-id="job.id" :browser-message-id="webClient ? messageId : undefined" @changed="load" />
        <p v-if="job.status === 'completed' && !job.result.length" class="muted">{{ job.count ? '此历史任务未保存结果快照，可到设置中查看候选。' : '未提取到候选内容。' }}</p>
        <ul v-if="job.result.length"><li v-for="(item, index) in job.result" :key="index"><span v-if="item.action" class="muted">[{{ { added: '新增', updated: '更新', reused: '复用', protected: '保留人工记录', blocked: '已拦截', skipped: '跳过' }[item.action] }}] </span>{{ resultText(item) }}<small v-if="item.reason" class="muted"> · {{ item.reason }}</small></li></ul>
      </section>
    </div>
  </el-popover>
</template>
<style scoped lang="scss">
.extraction-trigger { width: 24px; height: 24px; padding: 4px; margin: 0; }
.extraction-results { max-height: 400px; overflow-y: auto; overflow-wrap: anywhere; h3 { margin: 0 0 8px; font-size: 14px; } h4 { display: flex; justify-content: space-between; gap: 12px; margin: 0; font-size: 13px; span { font-size: 12px; font-weight: normal; color: var(--text-muted); } } .extraction-domain { border-top: 1px solid var(--line); margin-top: 12px; padding-top: 12px; } ul { padding-left: 18px; margin-bottom: 0; font-size: 13px; li { padding: 4px 0; white-space: pre-wrap; } } }
</style>
