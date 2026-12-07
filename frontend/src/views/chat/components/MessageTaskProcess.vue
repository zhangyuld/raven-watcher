<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowRight, ArrowUp, RefreshRight } from '@element-plus/icons-vue'
import { ElNotification } from 'element-plus'
import { decideRunTool } from '@/api/chat'
import { webClient } from '@/api/desktop/browser'
import { useAccountStore } from '@/stores/account'
import { visibleTaskActivities } from '../utils/taskActivities'
import WorkspaceApprovalCard from './WorkspaceApprovalCard.vue'
import CommandApprovalCard from './CommandApprovalCard.vue'
import CommandDetails from './CommandDetails.vue'
import type { Message, MessageActivity } from '@/types/chat'
/** Reasoning, execution and errors remain separate from the answer and reference list. */
const props = defineProps<{ message: Message; elapsed: string; actionDisabled?: boolean }>()
/** Retry remains an explicit message action even when process details are collapsed. */
const emit = defineEmits<{ retry: [message: Message]; open: []; close: [] }>()
const expanded = ref(false)
watch(expanded, (open) => { if (!open) emit('close') })
const account = useAccountStore()
const commandBlock = computed(() => props.message.activities?.find(item => item.capability_notice === 'workspace_command_blocked'))
const activities = computed(() => visibleTaskActivities((props.message.activities ?? []).filter(item => item.capability_notice !== 'workspace_command_blocked')))
const running = computed(() => ['pending', 'running'].includes(props.message.status))
type TimelineEntry = { kind: 'reasoning'; text: string } | { kind: 'tool'; start: MessageActivity; latest: MessageActivity }
const viewport = ref<HTMLElement | null>(null)
const processContent = ref<HTMLElement | null>(null)
const heading = ref<HTMLElement | null>(null)
const overflowing = ref(false)
const following = ref(true)
const ordered = computed(() => activities.value.every(item => typeof item.reasoning_offset === 'number'))
const timeline = computed<TimelineEntry[]>(() => {
  if (!ordered.value) return []
  const entries: TimelineEntry[] = []
  const executions = new Map<string, Extract<TimelineEntry, { kind: 'tool' }>>()
  const reasoning = props.message.reasoning
  let cursor = 0
  for (const item of activities.value) {
    const offset = Math.min(reasoning.length, Math.max(cursor, item.reasoning_offset ?? cursor))
    if (offset > cursor) entries.push({ kind: 'reasoning', text: reasoning.slice(cursor, offset) })
    cursor = offset
    const existing = item.execution_id && executions.get(item.execution_id)
    if (existing) existing.latest = item
    else {
      const entry = { kind: 'tool' as const, start: item, latest: item }
      entries.push(entry)
      if (item.execution_id) executions.set(item.execution_id, entry)
    }
  }
  if (cursor < reasoning.length) entries.push({ kind: 'reasoning', text: reasoning.slice(cursor) })
  return entries
})
const pendingExecution = computed(() => running.value
  ? timeline.value.find(entry => entry.kind === 'tool' && (entry.latest.tool_confirmation || entry.latest.workspace_approval || entry.latest.command_approval))
  : undefined)
const decision = ref<{ pending: boolean; error: string }>({ pending: false, error: '' })
watch(pendingExecution, (entry, previous) => {
  if (entry?.kind !== 'tool' || (previous?.kind === 'tool' && previous.latest.execution_id === entry.latest.execution_id)) return
  following.value = true
  expanded.value = true
  decision.value.error = ''
  if (entry.latest.command_approval && account.state.account?.admin) {
    ElNotification({ title: '外部命令待审批', message: '请在当前回复的任务过程查看命令详情。', type: 'warning' })
  }
}, { immediate: true })
/** Submit the decision for the tool version shown by the current timeline entry. */
async function confirmTool(activity: MessageActivity, action: 'enable' | 'skip'): Promise<void> {
  const { tool_confirmation: tool, execution_id: executionId } = activity
  if (!tool || !executionId || decision.value.pending) return
  decision.value = { pending: true, error: '' }
  try {
    await decideRunTool({ runId: tool.run_id, executionId, action })
  } catch (error) {
    decision.value.error = String(error)
  } finally {
    decision.value.pending = false
  }
}
const present = computed(() => running.value || ['failed', 'cancelled', 'interrupted'].includes(props.message.status) || !!(props.elapsed || props.message.reasoning || activities.value.length || props.message.error || props.message.action_error))
const statusLabels: Record<Message['status'], string> = { pending: '等待中', running: '进行中', completed: '已完成', failed: '失败，展开查看详情', cancelled: '已停止', interrupted: '已中断' }
watch(() => props.message.id, () => { following.value = true; expanded.value = running.value }, { immediate: true })
watch(() => props.message.status, (status, previous) => {
  if (!['pending', 'running'].includes(status)) expanded.value = false
  else if (!['pending', 'running'].includes(previous)) expanded.value = true
})
/** Anchor explicit disclosure while leaving automatic approvals and live updates in place. */
function toggle(): void {
  expanded.value = !expanded.value
  if (expanded.value) emit('open')
}
/** Collapse the log and return keyboard focus to its heading. */
function collapseProcess(): void {
  expanded.value = false
  heading.value?.focus({ preventScroll: true })
}

watch([viewport, processContent], ([element, content], _previous, onCleanup) => {
  if (!element || !content) { overflowing.value = false; return }
  /** Detect actual overflow as either the viewport or streamed content changes height. */
  function measure(): void {
    if (element) overflowing.value = element.scrollHeight > element.clientHeight + 1
  }
  const observer = new ResizeObserver(measure)
  observer.observe(element)
  observer.observe(content)
  measure()
  onCleanup(() => observer.disconnect())
}, { flush: 'post' })
/** Pause following while the user reads earlier events. */
function trackScroll(): void {
  const element = viewport.value
  if (element) following.value = element.scrollHeight - element.scrollTop - element.clientHeight <= 12
}
/** Resume following and move the process viewport to the newest event. */
function followLatest(): void {
  following.value = true
  const element = viewport.value
  if (element) element.scrollTop = element.scrollHeight
}
watch([viewport, running, () => props.message.reasoning, activities], () => {
  if (running.value && following.value) followLatest()
}, { flush: 'post' })
</script>
<template>
  <details v-if="present" class="task-process" :open="expanded">
    <summary ref="heading" :title="statusLabels[message.status]" @click.prevent="toggle">
      <el-icon class="task-chevron" aria-hidden="true"><ArrowRight /></el-icon>
      <span>任务过程<span class="task-status"> · {{ statusLabels[message.status] }}</span></span>
      <span v-if="elapsed" class="task-duration">用时 {{ elapsed }}</span>
      <el-button v-if="['failed', 'cancelled', 'interrupted'].includes(message.status)" class="retry-message" :loading="message.action_pending" text type="primary" :disabled="actionDisabled" @click.stop="emit('retry', message)"><el-icon><RefreshRight /></el-icon>重试</el-button>
    </summary>
    <div v-if="expanded" class="process-frame">
      <div ref="viewport" class="process-details" @scroll.passive="trackScroll">
        <div ref="processContent">
          <ol v-if="ordered" class="timeline" aria-label="任务时间线">
            <li v-for="(entry, index) in timeline" :key="index">
              <div v-if="entry.kind === 'reasoning'" class="reasoning"><h4>推理摘要</h4><div>{{ entry.text }}</div></div>
              <CommandApprovalCard v-else-if="running && entry.latest.command_approval && entry.latest.execution_id"
                :key="entry.latest.execution_id" :approval="entry.latest.command_approval" :identity="entry.latest.execution_id" />
              <WorkspaceApprovalCard v-else-if="running && entry.latest.workspace_approval && entry.latest.execution_id"
                :key="entry.latest.execution_id" :approval="entry.latest.workspace_approval" :identity="entry.latest.execution_id" />
              <section v-else-if="running && entry.latest.tool_confirmation" class="tool-confirmation" aria-label="待确认工具">
                <strong>{{ entry.latest.tool_confirmation.name }}</strong>
                <span class="tool-version">未启用 · {{ entry.latest.tool_confirmation.version }}</span>
                <p>{{ entry.latest.tool_confirmation.description }}</p>
                <p v-if="entry.latest.tool_confirmation.source_path"><code>{{ entry.latest.tool_confirmation.source_path }}</code></p>
                <p v-if="webClient && !account.state.account?.admin">当前设备可跳过此工具。请由管理员审核启用。</p>
                <p v-if="decision.error" class="error" role="alert">{{ decision.error }}</p>
                <div class="tool-actions">
                  <el-button v-if="!webClient || account.state.account?.admin" size="small" type="primary" :disabled="decision.pending" @click="confirmTool(entry.latest, 'enable')">启用并继续</el-button>
                  <el-button size="small" :disabled="decision.pending" @click="confirmTool(entry.latest, 'skip')">跳过并继续</el-button>
                </div>
              </section>
              <details v-else-if="entry.start.execution_id">
                <summary :class="{ error: entry.latest.level === 'error' }">{{ entry.latest.text }}</summary>
                <CommandDetails v-if="entry.start.command_detail || entry.start.command_approval"
                  :command="(entry.start.command_detail || entry.start.command_approval)!" />
                <p>{{ entry.start.text }}<template v-if="entry.start !== entry.latest"> → {{ entry.latest.text }}</template></p>
              </details>
              <span v-else :class="{ error: entry.latest.level === 'error' }">{{ entry.latest.text }}</span>
            </li>
          </ol>
          <template v-else>
          <section v-if="message.reasoning" class="reasoning"><h4>思考内容 / 推理摘要</h4><div>{{ message.reasoning }}</div></section>
          <section v-if="activities.length" class="activity-log">
            <h4>执行记录 / 工具执行</h4>
            <ol>
              <li v-for="(item, index) in activities" :key="index" :class="{ error: item.level === 'error' }">
                <details v-if="item.command_detail || item.command_approval">
                  <summary>{{ item.text }}</summary>
                  <CommandDetails :command="(item.command_detail || item.command_approval)!" />
                </details>
                <template v-else>{{ item.text }}</template>
              </li>
            </ol>
          </section>
          </template>
          <p v-if="message.error" class="error">{{ message.error }}</p>
          <p v-if="message.action_error" class="error" role="alert">{{ message.action_error }}</p>
        </div>
      </div>
      <el-button v-if="overflowing" class="process-collapse" circle size="small" aria-label="收起任务过程"
        @click="collapseProcess"><el-icon><ArrowUp /></el-icon></el-button>
    </div>
    <el-button v-if="expanded && running && !following" size="small" text @click="followLatest">回到最新</el-button>
  </details>
  <p v-if="commandBlock" class="command-block" role="status">{{ commandBlock.text }}</p>
</template>
<style scoped lang="scss">
.command-block {
  margin: 6px 0 12px;
  color: var(--text-muted);
  font-size: 12px;
}

.task-process {
  margin: 6px 0 16px;
  color: var(--text-muted);
  font-size: 12px;

  > summary {
    cursor: pointer;
    min-height: 26px;
    border-bottom: 1px solid var(--line);
    padding-bottom: 6px;
    .task-duration { margin-left: 12px; }
    .retry-message { margin-left: 8px; }
    .task-chevron { display: none; }
  }

  .process-frame {
    position: relative;
    .process-collapse {
      position: absolute;
      inset-inline-end: 8px;
      inset-block-end: 8px;
      margin: 0;
      background: var(--surface);
    }
  }

  .process-details {
    padding: 12px 0;
    max-height: min(360px, 45dvh);
    overflow: auto;
    overflow-anchor: none;
    overflow-wrap: anywhere;
    h4 { margin: 0 0 4px; font-size: 12px; font-weight: 500; }
    section + section { margin-top: 16px; }
    .reasoning > div { white-space: pre-wrap; user-select: text; }
    ol { padding-inline-start: 20px; margin: 0; }
    li { padding-block: 4px; }
    details > summary { cursor: pointer; }
    .tool-confirmation {
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 12px;
      .tool-version { margin-inline-start: 8px; }
      .tool-actions { display: flex; flex-wrap: wrap; gap: 8px; }
      .tool-actions > * { margin: 0; }
    }
  }
}
@media (max-width: 767px) {
  .task-process {
    > summary {
      display: flex; align-items: center; gap: 6px; list-style: none;
      &::-webkit-details-marker, .task-status { display: none; }
      .task-chevron { display: inline-flex; }
      .task-duration, .retry-message { margin-left: 0; }
    }
    &[open] > summary .task-chevron { transform: rotate(90deg); }
    .process-details { color: var(--text-muted); }
  }
}
@media (max-width: 767px) and (prefers-reduced-motion: no-preference) {
  .task-process > summary .task-chevron { transition: transform 160ms ease; }
}
</style>
