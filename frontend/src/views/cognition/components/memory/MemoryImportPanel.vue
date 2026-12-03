<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, type VNode } from 'vue'
import { ElMessage } from 'element-plus'
import { getMemoryTemplate, previewMemoryImport, confirmMemoryImport } from '@/api/cognition/memoryManagement'
import type { MemoryImportPreview, MemoryImportResult } from '@/api/cognition/memoryManagement'
/** Writes from other memory controls block import publication. */
defineProps<{ disabled: boolean }>()
/** Refresh memory data after publication and guard settings navigation during a write. */
const emit = defineEmits<{ changed: []; busy: [value: boolean] }>()
/** Workspace actions share the same row while import state and dialogs remain local. */
defineSlots<{ before?(): VNode[]; after?(): VNode[] }>()
/** All transient import data belongs to this settings module. */
interface ImportState { open: boolean; loading: boolean; saving: boolean; downloading: boolean; error: string; preview: MemoryImportPreview | null; result: MemoryImportResult | null }
const state = reactive<ImportState>({ open: false, loading: false, saving: false, downloading: false, error: '', preview: null, result: null })
const input = ref<HTMLInputElement>()
const resultText = computed(() => state.result ? `已导入 ${state.result.memories} 条记忆；跳过 ${state.result.skipped} 行，失败 ${state.result.invalid} 行。` : '')
let generation = 0
const statuses = { valid: '校验通过', skipped: '跳过', invalid: '失败' }
/** Download a blank workbook without exposing authentication in a URL. */
async function download(): Promise<void> {
  state.downloading = true; state.error = ''
  try {
    const blob = await getMemoryTemplate(), url = URL.createObjectURL(blob)
    const link = document.createElement('a'); link.href = url; link.download = '渡鸦记忆导入模板.xlsx'; link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch (error) { state.error = String(error) }
  finally { state.downloading = false }
}
/** Preview one explicitly selected workbook, clearing stale results before the request. */
async function selected(event: Event): Promise<void> {
  const element = event.target as HTMLInputElement, file = element.files?.[0]
  element.value = ''
  if (!file) return
  const ticket = ++generation
  state.open = true; state.loading = true; state.error = ''; state.preview = null; state.result = null
  try { const preview = await previewMemoryImport({ file }); if (ticket === generation) state.preview = preview }
  catch (error) { if (ticket === generation) state.error = String(error) }
  finally { if (ticket === generation) state.loading = false }
}
/** Keep validation failures visible; publish only valid rows after the explicit click. */
async function confirm(): Promise<void> {
  if (!state.preview || state.saving || state.result) return
  state.saving = true; state.error = ''; emit('busy', true)
  try { state.result = await confirmMemoryImport({ previewId: state.preview.preview_id }); state.open = false; state.preview = null; ElMessage.success(resultText.value); emit('changed') }
  catch (error) { state.error = String(error) }
  finally { state.saving = false; emit('busy', false) }
}
/** Ignore any late preview response after dismissal. */
function close(done: () => void): void { if (!state.saving) { generation++; state.loading = false; state.open = false; done() } }
onBeforeUnmount(() => { generation++ })
</script>
<template>
  <div class="memory-import-panel">
    <div class="import-actions" aria-label="长期记忆操作">
      <slot name="before" />
    <el-button :loading="state.downloading" :disabled="disabled" @click="download">下载记忆模板</el-button>
    <el-button :disabled="disabled || state.saving" @click="input?.click()">快速导入记忆</el-button>
      <slot name="after" />
    </div>
    <input ref="input" type="file" accept=".xlsx" hidden @change="selected" />
    <p v-if="state.result" role="status">{{ resultText }}</p>
    <p v-if="state.error && !state.open" class="error" role="alert">{{ state.error }}</p>
    <el-dialog v-model="state.open" title="记忆导入预览" width="min(900px, 94vw)" class="memory-import-dialog" align-center append-to-body :before-close="close" :close-on-click-modal="!state.saving" :close-on-press-escape="!state.saving">
      <p class="muted">导入记忆为独立人工来源，默认长久保留。完全重复内容跳过，同键不同内容保留并列，失败行不导入；过期记忆不参与检索。</p>
      <p v-if="state.loading">正在校验文件…</p>
      <p v-if="state.error" class="error" role="alert">{{ state.error }}</p>
      <template v-if="state.preview">
        <p>通过 {{ state.preview.valid }} 行 · 跳过 {{ state.preview.skipped }} 行 · 失败 {{ state.preview.invalid }} 行</p>
        <el-table :data="state.preview.items" max-height="360" size="small">
          <el-table-column prop="sheet" label="工作表" width="85" /><el-table-column prop="row" label="行号" width="65" />
          <el-table-column label="结果" width="90"><template #default="{ row }">{{ statuses[row.status as keyof typeof statuses] }}</template></el-table-column>
          <el-table-column prop="message" label="内容 / 原因" />
        </el-table>
      </template>
      <template #footer><el-button :disabled="state.saving" @click="close(() => {})">关闭</el-button><el-button :disabled="state.loading || state.saving || disabled" @click="input?.click()">重新选择文件</el-button><el-button type="primary" :disabled="!state.preview?.valid || !!state.result || state.loading || disabled" :loading="state.saving" @click="confirm">确认导入有效行</el-button></template>
    </el-dialog>
  </div>
</template>
<style scoped lang="scss">
.import-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; :deep(.el-button) { margin: 0; } }
.memory-import-panel { margin: 12px 0; }
:global(.memory-import-dialog) { display: flex; flex-direction: column; max-height: calc(100dvh - 32px); }
:global(.memory-import-dialog .el-dialog__body) { min-height: 0; overflow-y: auto; }
:global(.memory-import-dialog .el-dialog__header), :global(.memory-import-dialog .el-dialog__footer) { flex: 0 0 auto; }
</style>
