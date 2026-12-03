<script setup lang="ts">
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { Download, RefreshRight, TopRight } from '@element-plus/icons-vue'
import { getDocumentLayout, getDocumentText, readPreviewDocument } from '@/api/chat/documentPreview'
import { androidFileOpen, openAndroidDocument } from '@/api/desktop/android'
import { remoteDesktop, webClient } from '@/api/desktop/browser'
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'
import type { DocumentLayout, DocumentText, PreviewDocument } from '@/types/documentPreview'
import MarkdownContent from './MarkdownContent.vue'
import DocumentGridPreview from './DocumentGridPreview.vue'
import DocumentExcelPreview from './DocumentExcelPreview.vue'

const DocumentPdfPreview = defineAsyncComponent(() => import('./DocumentPdfPreview.vue'))

/** The workspace owns the selected file and independent collapse state. */
const props = defineProps<{ item: PreviewDocument; active: boolean }>()
/** Collapse preserves the loaded view; close releases the selected file. */
interface DocumentPreviewState<T> {
  result: T | null
  loading: boolean
  error: string
}
type PreviewMode = 'pdf' | 'grid' | 'excel' | 'document' | 'model' | 'external'
const state = ref<DocumentPreviewState<DocumentText>>({ result: null, loading: false, error: '' })
const layout = ref<DocumentPreviewState<DocumentLayout>>({ result: null, loading: false, error: '' })
const mobile = useMobileLayout()
const mobilePreview = computed(() => mobile.value && webClient && !remoteDesktop)
const markdown = computed(() => /\.(md|markdown)$/i.test(props.item.name))
const mode = computed<PreviewMode>(() => {
  const name = props.item.name
  if (/\.pdf$/i.test(name)) return 'pdf'
  if (/\.xlsx$/i.test(name)) return 'excel'
  if (/\.(csv|tsv)$/i.test(name)) return 'grid'
  if (markdown.value) return 'document'
  if (mobilePreview.value) return 'model'
  if (/\.pptx?$/i.test(name)) return 'external'
  if (/\.(docx?|xls)$/i.test(name)) return 'model'
  return 'document'
})
const layoutMode = computed(() => mode.value === 'pdf' || mode.value === 'grid')
const previewTitle = computed(() => {
  if (markdown.value) return 'Markdown 预览'
  if (mode.value === 'excel' || mode.value === 'grid') return '表格预览'
  if (mobilePreview.value) return '文档预览'
  if (mode.value === 'pdf') return 'PDF 预览'
  if (mode.value === 'model') return '模型读取内容'
  if (mode.value === 'external') return '演示文稿'
  return '文档预览'
})
const attempt = ref(0)
const layoutAttempt = ref(0)
const sheet = ref(0)
const offset = ref(0)
const downloading = ref(false)
const opening = ref(false)
const fileError = ref('')
const canOpenOriginal = androidFileOpen || typeof window.desktop.openOriginalDocument === 'function'
const reading = ref<HTMLElement | null>(null)

const identity = computed(() => `${props.item.source}:${props.item.id}`)

watch([identity, mode], () => {
  state.value = { result: null, loading: false, error: '' }
  layout.value = { result: null, loading: false, error: '' }
  sheet.value = 0; offset.value = 0
  fileError.value = ''
  if (reading.value) reading.value.scrollTop = 0
}, { immediate: true, flush: 'sync' })

watch([identity, mode, attempt], async ([, shown], _, onCleanup) => {
  if (shown !== 'model' && shown !== 'document') return
  let stale = false
  onCleanup(() => { stale = true })
  state.value = { result: null, loading: true, error: '' }
  try {
    const result = await getDocumentText(props.item)
    if (!stale) state.value.result = result
  } catch (error) {
    if (!stale) state.value.error = error instanceof Error ? error.message : '无法读取文件。'
  } finally {
    if (!stale) state.value.loading = false
  }
}, { immediate: true })

watch([identity, mode, sheet, offset, layoutAttempt], async (_, __, onCleanup) => {
  if (!layoutMode.value) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  layout.value = { result: null, loading: true, error: '' }
  try {
    const result = await getDocumentLayout({ item: props.item, sheet: sheet.value, offset: offset.value, signal: controller.signal })
    if (!controller.signal.aborted) layout.value.result = result
  } catch (error) {
    if (!controller.signal.aborted) layout.value.error = error instanceof Error ? error.message : '无法加载预览。'
  } finally {
    if (!controller.signal.aborted) layout.value.loading = false
  }
}, { immediate: true })

/** Download the selected original with the same credentials as the attachment card. */
async function download(): Promise<void> {
  const item = props.item
  const current = identity.value
  downloading.value = true
  fileError.value = ''
  try {
    const blob = await readPreviewDocument(item)
    if (identity.value !== current) return
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = item.name
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 10000)
  } catch (error) {
    if (identity.value === current) fileError.value = String(error)
  } finally {
    downloading.value = false
  }
}

/** Open an authenticated copy of the selected file on this computer. */
async function openOriginal(): Promise<void> {
  const { id, source } = props.item
  if (androidFileOpen) { openAndroidDocument(props.item); return }
  const current = identity.value
  opening.value = true
  fileError.value = ''
  try {
    await window.desktop.openOriginalDocument?.({ id, source })
  } catch (error) {
    if (identity.value === current) fileError.value = String(error).replace(/^Error: Error invoking remote method '[^']+': (Error: )?/, '')
  } finally {
    opening.value = false
  }
}
</script>

<template>
  <section class="attachment-pane" aria-label="文件预览">
    <div class="preview-panel">
      <header class="preview-tools">
        <strong>{{ previewTitle }}</strong>
        <el-button text :icon="Download" :loading="downloading" @click="download">下载</el-button>
        <el-button v-if="canOpenOriginal" text :icon="TopRight" :loading="opening" @click="openOriginal">{{ mobilePreview ? '用系统应用打开' : '本机应用打开' }}</el-button>
      </header>
      <p v-if="fileError" class="preview-error" role="alert">{{ fileError }}</p>
      <div ref="reading" class="preview-reading" :class="{ 'workbook-reading': mode === 'excel' }"
        :aria-busy="layoutMode ? layout.loading : state.loading">
        <template v-if="layoutMode">
          <p v-if="layout.loading" role="status">正在加载预览…</p>
          <template v-else-if="layout.error">
            <p role="alert">{{ layout.error }}</p>
            <el-button text :icon="RefreshRight" @click="layoutAttempt++">重试</el-button>
          </template>
          <DocumentPdfPreview v-else-if="layout.result?.kind === 'pdf'" :data="layout.result.data" />
          <DocumentGridPreview v-else-if="layout.result?.kind === 'grid'" :grid="layout.result" :sheet="sheet" :offset="offset"
            @sheet="sheet = $event; offset = 0" @offset="offset = $event" />
        </template>
        <DocumentExcelPreview v-else-if="mode === 'excel'" :key="identity" :item="item" :active="active" />
        <p v-else-if="mode === 'external'">{{ canOpenOriginal ? '请用本机应用查看此演示文稿。' : '请下载后用本机应用查看此演示文稿。' }}</p>
        <template v-else>
          <p v-if="state.loading" role="status">正在读取文件…</p>
          <template v-else-if="state.error"><p role="alert">{{ state.error }}</p><el-button text :icon="RefreshRight" @click="attempt++">重试</el-button></template>
          <template v-else-if="state.result">
            <div v-if="mode === 'document'">
              <MarkdownContent v-if="state.result.kind === 'markdown' && state.result.text" :text="state.result.text" :streaming="false" />
              <pre v-else>{{ state.result.text || '未提取到可预览的文字，可下载原文件查看。' }}</pre>
              <p v-if="state.result.truncated">仅展示前 100,000 字符，完整内容请下载查看。</p>
            </div>
            <div v-else>
              <p v-if="!mobilePreview && item.source === 'attachment'">这里显示文件提取正文的前 6,000 字符。实际随消息发送的节选还受本轮上下文和其他附件影响，模型可按需分页读取。</p>
              <pre>{{ (state.result.model_text ?? state.result.text) || '未提取到正文。' }}</pre>
              <p v-if="state.result.model_truncated ?? state.result.truncated">还有更多正文未在此展示。</p>
            </div>
          </template>
        </template>
      </div>
    </div>
  </section>
</template>

<style scoped lang="scss">
.attachment-pane {
  .preview-tools {
    display: flex; align-items: center; flex: none; gap: 4px; padding: 4px 12px;
    border-bottom: 1px solid var(--line);
    strong { flex: 1; min-width: 0; font-size: 12px; font-weight: 600; color: var(--text-muted); overflow-wrap: anywhere; }
    .el-button { flex-shrink: 0; min-height: 36px; padding: 5px 7px; margin: 0; font-size: 12px; }
  }
  .preview-error { margin: 6px 12px; color: var(--el-color-danger); font-size: 12px; overflow-wrap: anywhere; }
  height: 100%; min-height: 0;
  .preview-panel { display: flex; flex-direction: column; height: 100%; }
  .preview-reading {
    flex: 1; min-height: 0; overflow: auto; padding: 16px; overflow-wrap: anywhere;
    &.workbook-reading { overflow: hidden; padding: 0; }
    p { color: var(--text-muted); font-size: 12px; }
    pre { margin: 0; font-size: 13px; white-space: pre-wrap; }
  }
}
</style>
