<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import * as api from '@/api/cognition/memory'
import { useSettingsStore } from '@/stores/settings'
import type { MemoryStatus, MemoryRestorePreview, MemorySummary, MemoryIndexJob } from '@/types/memory'
import MemoryRestoreDialog from './MemoryRestoreDialog.vue'
import MemorySummaryList from './MemorySummaryList.vue'
/** Parent refreshes the facts list after restoration; operations participate in navigation protection. */
const emit = defineEmits<{ changed: []; busy: [value: boolean]; dirty: [value: boolean] }>()
/** Local maintenance state is not shared outside the memory settings module. */
interface MaintenanceState { status: MemoryStatus | null; loading: boolean; busy: boolean; error: string; result: string; budget: number; owner: string; preview: MemoryRestorePreview | null }
const state = reactive<MaintenanceState>({ status: null, loading: false, busy: false, error: '', result: '', budget: 1500, owner: '__all__', preview: null })
const settings = useSettingsStore()
const owners = computed(() => settings.settings?.personas.map(p => ({ id: p.id, name: p.name })) ?? [])
const indexLabels: Record<MemoryIndexJob['status'], string> = { idle: '尚未重建', running: '重建中', completed: '已完成', failed: '失败', cancelled: '已取消', interrupted: '已中断' }
const fileInput = ref<HTMLInputElement>()
let timer: ReturnType<typeof setTimeout> | undefined
let disposed = false
watch(() => state.busy || state.status?.job.status === 'running', value => emit('busy', value))
watch(() => state.budget !== state.status?.settings.token_budget && !!state.status || !!state.preview, value => emit('dirty', value))
/** Read status without overwriting an unsaved budget draft during polling. */
async function load(initial = false): Promise<void> {
  const status = await api.getMemoryStatus()
  if (disposed) return
  const clean = !state.status || state.budget === state.status.settings.token_budget
  state.status = status
  if (initial || clean) state.budget = status.settings.token_budget
}
/** Retain failed editor/restore input while surfacing actionable local feedback. */
async function perform(action: () => Promise<unknown>, result = ''): Promise<void> {
  if (state.busy) return
  state.busy = true; state.error = ''; state.result = ''
  try { await action(); await load(); if (result) state.result = result }
  catch (error) { state.error = String(error) }
  finally { state.busy = false }
}
/** Start/retry indexing only after the user acknowledges the online text transfer. */
async function rebuild(): Promise<void> {
  try { await ElMessageBox.confirm('将全部正式记忆与摘要发送给知识库中配置的在线 Embedding 模型生成向量，原文保留。继续？', '重建记忆索引', { confirmButtonText: '重建', cancelButtonText: '取消' }) } catch { return }
  await perform(api.rebuildMemoryIndex)
}
/** Persist the budget draft through a script-level callback. */
async function saveBudget(): Promise<void> { await perform(() => api.saveMemorySettings({ token_budget: state.budget }), '记忆预算已保存') }
/** Create a portable archive using the explicitly selected scope. */
async function exportArchive(): Promise<void> {
  await perform(async () => {
    const blob = await api.exportMemory({ persona_ids: state.owner === '__all__' ? null : [state.owner] })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = `raven-memory-${Date.now()}.zip`; anchor.click()
    setTimeout(() => URL.revokeObjectURL(url), 60000)
  }, '导出已交给下载管理器，请保存ZIP文件。')
}
/** Reset native selection so a failed archive can be selected again. */
async function selectedArchive(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement, file = input.files?.[0]; input.value = ''
  if (file) await perform(async () => { state.preview = await api.previewMemoryRestore({ file }) })
}
/** Restore after the preview; preserve it on failure for correction and retry. */
async function restore(value: { preview_id: string; mapping: Record<string, string>; create_personas: boolean }): Promise<void> {
  await perform(async () => {
    const result = await api.restoreMemory(value)
    state.preview = null
    state.result = `${result.message}；恢复 ${result.restored}，跳过 ${result.skipped}。备份：${result.backup}`
    await settings.load(); emit('changed')
  })
}
/** Save a human correction without regenerating unrelated synopses. */
async function editSummary(item: MemorySummary): Promise<void> {
  try {
    const result = await ElMessageBox.prompt('修改后将停止自动覆盖此摘要。', '编辑会话摘要', { inputValue: item.text, inputType: 'textarea', inputValidator: value => !!value.trim() && value.length <= 4000 || '请输入1–4000字符', confirmButtonText: '保存', cancelButtonText: '取消' })
    await perform(() => api.updateMemorySummary({ id: item.id, text: result.value }), '摘要已更新')
  } catch { /* Cancel leaves the original synopsis unchanged. */ }
}
/** Keep the deletion decision durable so background compaction cannot recreate it. */
async function removeSummary(item: MemorySummary): Promise<void> {
  try { await ElMessageBox.confirm('删除该摘要并阻止自动重建？原对话保留。', '删除会话摘要', { confirmButtonText: '删除', cancelButtonText: '取消' }) } catch { return }
  await perform(() => api.deleteMemorySummary({ id: item.id }), '摘要已删除')
}
/** Historical backfill is explicit and limited to actual conversations of the selected persona. */
async function history(): Promise<void> {
  if (!state.owner || state.owner === '__all__') return
  try { await ElMessageBox.confirm('从该人格已参与、允许记忆的历史聊天生成用户原话摘要，不调用模型。继续？', '生成历史记忆', { confirmButtonText: '生成', cancelButtonText: '取消' }) } catch { return }
  await perform(() => api.summarizeMemoryHistory({ persona_id: state.owner }), '已更新符合条件的历史摘要')
}
/** Poll only status; no automatic embedding generation occurs. */
async function poll(): Promise<void> {
  try { if (!state.busy) await load() } catch { /* Explicit refresh exposes transport failures. */ }
  if (!disposed) timer = setTimeout(poll, 2500)
}
onMounted(async () => { state.loading = true; try { await load(true) } catch (error) { state.error = String(error) } finally { state.loading = false; if (!disposed) timer = setTimeout(poll, 2500) } })
onUnmounted(() => { disposed = true; clearTimeout(timer) })
</script>
<template>
  <section class="memory-maintenance" aria-label="跨会话记忆管理">
    <details open class="memory-backup-details"><summary>跨会话记忆与备份</summary>
    <p class="muted">原文保存在SQLite及下方文件夹，向量可随时重建。会话关闭记忆后不读写跨会话记忆及图谱；当前窗口聊天上下文保留。</p>
    <div class="maintenance-controls"><label>记忆预算 <el-input-number v-if="state.status" v-model="state.budget" :min="200" :max="3000" :step="100" :disabled="state.busy || !state.status" size="small" /></label><el-button size="small" :disabled="state.busy || !state.status" @click="saveBudget">保存预算</el-button><span class="muted">保守token估算，默认1500，整场多人讨论共用；不包含当前窗口历史。</span></div>
    <p class="memory-path">{{ state.status?.directory || '正在读取文件目录…' }}</p>
    <p v-if="state.status?.sync_error" class="error" role="alert">{{ state.status.sync_error }}</p>
    <div class="maintenance-controls"><el-button size="small" :disabled="state.busy" @click="perform(api.syncMemoryFiles, '记忆文件已重新同步')">同步文件</el-button><el-button size="small" :disabled="state.busy" @click="perform(() => load())">刷新状态</el-button><span class="muted">原文 {{ state.status?.records ?? 0 }} 条 · 当前空间已索引 {{ state.status?.indexed ?? 0 }} 条 · {{ state.status?.index_compatible ? '索引空间匹配' : '全文检索可用，向量未建或模型已变化' }}</span></div>
    <div class="maintenance-controls"><el-button size="small" type="primary" :disabled="state.busy || state.status?.job.status === 'running'" @click="rebuild">重建全部记忆索引</el-button><el-button v-if="state.status?.job.status === 'running'" size="small" :disabled="state.busy" @click="perform(api.cancelMemoryIndex)">取消重建</el-button><span class="muted">{{ indexLabels[state.status?.job.status ?? 'idle'] }}<template v-if="state.status?.job.total"> {{ state.status.job.completed }}/{{ state.status.job.total }}</template></span></div>
    <p v-if="state.status?.job.error" class="error">{{ state.status.job.error }}</p>
    <div class="maintenance-controls"><el-select v-model="state.owner" size="small" aria-label="记忆导出与历史范围"><el-option label="全部人格与通用记忆" value="__all__" /><el-option label="用户通用记忆" value="" /><el-option v-for="person in owners" :key="person.id" :label="person.name" :value="person.id" /></el-select><el-button size="small" :disabled="state.busy" @click="exportArchive">导出记忆</el-button><el-button size="small" :disabled="state.busy" @click="fileInput?.click()">恢复记忆</el-button><el-button size="small" :disabled="state.busy || !state.owner || state.owner === '__all__'" @click="history">生成历史记忆</el-button></div>
    <input ref="fileInput" type="file" accept=".zip" hidden aria-label="选择记忆恢复包" @change="selectedArchive" />
    <p v-if="state.error" class="error" role="alert">{{ state.error }}</p><p v-if="state.result" class="muted">{{ state.result }}</p>
    <MemorySummaryList :items="state.status?.summaries ?? []" :owners="owners" :busy="state.busy" @edit="editSummary" @remove="removeSummary" />
    </details>
    <MemoryRestoreDialog :preview="state.preview" :busy="state.busy" :error="state.error" @close="state.preview = null" @restore="restore" />
  </section>
</template>
<style scoped lang="scss">
.memory-backup-details > summary { cursor: pointer; font-weight: 600; font-size: 14px; }
.memory-maintenance { border: 1px solid var(--line); border-radius: 8px; padding: 12px; margin: 16px 0; h3 { margin: 0 0 8px; } p { font-size: 13px; } .memory-path { overflow-wrap: anywhere; user-select: text; } .maintenance-controls { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 10px 0; .el-button { margin-left: 0; } .el-select { width: 220px; } label { display: flex; align-items: center; gap: 8px; font-size: 13px; } } }
</style>
