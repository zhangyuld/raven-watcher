<script setup lang="ts">
import { markRaw, onMounted, ref, watch } from 'vue'
import { getDocument, GlobalWorkerOptions, type PDFDocumentProxy } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'

/** Authenticated PDF bytes from the selected attachment or generated file. */
const props = defineProps<{ data: Uint8Array<ArrayBuffer> }>()
GlobalWorkerOptions.workerSrc = workerUrl
const pdf = ref<PDFDocumentProxy | null>(null)
const page = ref(1)
const zoom = ref(1)
const width = ref(0)
const viewport = ref<HTMLElement | null>(null)
const canvas = ref<HTMLCanvasElement | null>(null)
const error = ref('')

onMounted(() => {
  watch(viewport, (element, _, onCleanup) => {
    if (!element) return
    const observer = new ResizeObserver(() => { width.value = element.clientWidth })
    observer.observe(element)
    onCleanup(() => observer.disconnect())
  }, { immediate: true })
})

watch(() => props.data, async (data, _, onCleanup) => {
  const task = getDocument({ data: data.slice(), isEvalSupported: false, maxImageSize: 20_000_000 })
  let stale = false
  onCleanup(() => { stale = true; void task.destroy().catch(() => {}) })
  pdf.value = null; page.value = 1; zoom.value = 1; error.value = ''
  try {
    const document = await task.promise
    if (!stale) pdf.value = markRaw(document)
  } catch {
    if (!stale) error.value = '无法打开 PDF 版式。文件可能已加密或损坏。'
  }
}, { immediate: true })

watch([pdf, page, zoom, width, canvas], async ([document, number, scale, available, surface], _, onCleanup) => {
  if (!document || !available || !surface) return
  let stale = false
  let cancel: (() => void) | undefined
  onCleanup(() => { stale = true; cancel?.() })
  try {
    const sheet = await document.getPage(number)
    if (stale) return
    const dimensions = sheet.getViewport({ scale: 1 })
    const view = sheet.getViewport({ scale: Math.min(available / dimensions.width, 2) * scale })
    const density = Math.min(window.devicePixelRatio || 1, Math.sqrt(8_000_000 / (view.width * view.height)))
    surface.width = Math.max(1, Math.floor(view.width * density))
    surface.height = Math.max(1, Math.floor(view.height * density))
    surface.style.width = `${view.width}px`
    surface.style.height = `${view.height}px`
    const context = surface.getContext('2d')
    if (!context) throw new Error('Canvas 不可用')
    error.value = ''
    const render = sheet.render({ canvasContext: context, viewport: view, transform: [density, 0, 0, density, 0, 0] })
    cancel = () => render.cancel()
    await render.promise
  } catch {
    if (!stale) error.value = '当前页面渲染失败，可翻页或下载原文件。'
  }
}, { flush: 'post' })
</script>

<template>
  <div class="pdf-preview">
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else-if="!pdf" role="status">正在打开页面…</p>
    <template v-if="pdf">
      <div class="pdf-controls" aria-label="PDF 页面操作">
        <el-button size="small" :disabled="page <= 1" @click="page--">上一页</el-button>
        <span aria-live="polite">{{ page }} / {{ pdf.numPages }}</span>
        <el-button size="small" :disabled="page >= pdf.numPages" @click="page++">下一页</el-button>
        <el-button size="small" aria-label="缩小页面" :disabled="zoom <= 0.75" @click="zoom -= 0.25">−</el-button>
        <el-button size="small" aria-label="放大页面" :disabled="zoom >= 2" @click="zoom += 0.25">＋</el-button>
      </div>
      <div ref="viewport" class="pdf-page">
        <canvas ref="canvas" role="img" :aria-label="`文档第 ${page} 页`" />
      </div>
    </template>
  </div>
</template>

<style scoped lang="scss">
.pdf-preview {
  .pdf-controls {
    display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin-bottom: 10px;
    .el-button { margin: 0; }
  }
  .pdf-page {
    overflow-x: auto;
    canvas { display: block; margin: 0 auto; background: white; }
  }
}
</style>
