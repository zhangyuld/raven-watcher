<script setup lang="ts">
import { computed, markRaw, ref, watch, type Component } from 'vue'
import { RefreshRight } from '@element-plus/icons-vue'
import { readPreviewDocument } from '@/api/chat/documentPreview'
import type { PreviewDocument } from '@/types/documentPreview'

/** Preview the original workbook when the parent makes this file tab visible. */
const props = defineProps<{ item: PreviewDocument; active: boolean }>()
/** Keep download and renderer errors in the workbook tab. */
interface WorkbookPreviewState {
  phase: 'loading' | 'rendering' | 'ready' | 'error'
  source: string | null
  error: string
}
const state = ref<WorkbookPreviewState>({ phase: 'loading', source: null, error: '' })
const renderer = ref<Component | null>(null)
const attempt = ref(0)
const showWorkbook = ref(false)
const busy = computed(() => state.value.phase === 'loading' || state.value.phase === 'rendering')
const workbookOptions = { minColLength: 12, minRowLength: 30, showContextmenu: false }

watch([() => props.active, () => state.value.source], ([active, source]) => {
  if (!source) showWorkbook.value = false
  else if (active) showWorkbook.value = true
}, { flush: 'sync' })
watch(attempt, async (_, __, onCleanup) => {
  const controller = new AbortController()
  let source: string | undefined
  onCleanup(() => {
    controller.abort()
    if (source) URL.revokeObjectURL(source)
  })
  state.value = { phase: 'loading', source: null, error: '' }
  try {
    const [module, , blob] = await Promise.all([
      import('@vue-office/excel'),
      import('@vue-office/excel/lib/index.css'),
      readPreviewDocument(props.item, controller.signal),
    ])
    if (blob.size > 20 * 1024 * 1024) throw new Error('文件超过 20 MB 预览上限，可下载或用本机应用打开。')
    if (controller.signal.aborted) return
    source = URL.createObjectURL(blob)
    renderer.value = markRaw(module.default as unknown as Component)
    state.value = { phase: 'rendering', source, error: '' }
  } catch (error) {
    if (!controller.signal.aborted) state.value = {
      phase: 'error', source: null, error: error instanceof Error ? error.message : '无法读取工作簿。',
    }
  }
}, { immediate: true })

/** Report successful rendering once the spreadsheet view is ready. */
function rendered(): void {
  if (state.value.phase === 'rendering') state.value.phase = 'ready'
}

/** Offer retry and keep the original-file actions available after renderer failure. */
function renderFailed(): void {
  state.value = { phase: 'error', source: null, error: '无法预览此工作簿，可下载或用本机应用打开。' }
}
</script>

<template>
  <div class="workbook" :aria-busy="busy">
    <p v-if="busy" class="workbook-loading" role="status">正在加载工作簿…</p>
    <div v-if="state.error" class="workbook-error">
      <p role="alert">{{ state.error }}</p>
      <el-button text :icon="RefreshRight" @click="attempt++">重试</el-button>
    </div>
    <component :is="renderer" v-if="renderer && showWorkbook" class="workbook-sheet" :src="state.source"
      :options="workbookOptions" @rendered="rendered" @error="renderFailed" />
  </div>
</template>

<style scoped lang="scss">
.workbook {
  position: relative; height: 100%; min-height: 0; overflow: hidden;
  .workbook-sheet {
    height: 100%;
    :deep(.x-spreadsheet-menu > li:first-child > .x-spreadsheet-icon) { display: none; }
  }
  .workbook-loading, .workbook-error { padding: 12px 16px; font-size: 12px; color: var(--text-muted); }
  .workbook-loading {
    position: absolute; z-index: 1; inset: 0; margin: 0; background: var(--surface);
  }
}
</style>
