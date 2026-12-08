<script setup lang="ts">
import { computed, inject, onBeforeUnmount, ref, watch } from 'vue'
import { Close, Document, Grid, Picture, Reading, RefreshRight, VideoPlay } from '@element-plus/icons-vue'
import { readAttachment } from '@/api/chat/attachments'
import type { AttachmentCard } from '@/types/chat'
import AttachmentImagePreview from './AttachmentImagePreview.vue'
import { attachmentPreviewKey } from './attachmentPreviewContext'
/** One input file or in-progress upload; removal only unlinks the pending draft. */
const props = defineProps<{ item: AttachmentCard; removable?: boolean; disabled?: boolean }>()
/** The owning draft store controls unlink and upload retry. */
const emit = defineEmits<{ remove: [id: string]; retry: [id: string] }>()
const openDocument = inject(attachmentPreviewKey, null)
const typeIcon = computed(() => {
  const name = props.item.name
  if (props.item.kind === 'image') return Picture
  if (/\.(xlsx|csv|tsv)$/i.test(name)) return Grid
  if (/\.pptx?$/i.test(name)) return VideoPlay
  if (/\.(md|markdown|txt)$/i.test(name)) return Reading
  return Document
})
const image = ref('')
const preview = ref(false)
const loading = ref(false)
const error = ref('')
let disposed = false
const urls = new Set<string>()
watch(() => [props.item.id, props.item.status] as const, async (_, _previous, onCleanup) => {
  image.value = ''; error.value = ''
  let stale = false
  onCleanup(() => { stale = true })
  if (props.item.kind !== 'image' || props.item.status) return
  try {
    const blob = await readAttachment({ id: props.item.id })
    const value = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result))
      reader.onerror = () => reject(new Error('图片读取失败'))
      reader.readAsDataURL(blob)
    })
    if (!stale && !disposed) image.value = value
  } catch (reason) { if (!stale && !disposed) error.value = String(reason) }
}, { immediate: true })
/** Download one immutable local file through authenticated transport. */
async function download(): Promise<void> {
  loading.value = true; error.value = ''
  try {
    const blob = await readAttachment({ id: props.item.id })
    if (disposed) return
    const url = URL.createObjectURL(blob)
    urls.add(url)
    const anchor = document.createElement('a')
    anchor.href = url; anchor.download = props.item.name; anchor.click()
    setTimeout(() => { URL.revokeObjectURL(url); urls.delete(url) }, 10000)
  } catch (reason) { error.value = String(reason) }
  finally { loading.value = false }
}
/** Route images to their dialog and documents to the owning chat preview. */
function open(): void {
  if (props.item.status === 'failed') { emit('retry', props.item.id); return }
  if (props.item.status) return
  if (props.item.kind === 'image') preview.value = true
  else if (openDocument) openDocument({ source: 'attachment', id: props.item.id, name: props.item.name })
  else void download()
}
onBeforeUnmount(() => { disposed = true; urls.forEach(url => URL.revokeObjectURL(url)); urls.clear() })
</script>
<template>
  <div class="attachment-card" :class="{ failed: item.status === 'failed' || error }" :data-attachment-id="item.id" :title="[item.name, item.error || error].filter(Boolean).join('\n')">
    <button class="attachment-open" type="button" :aria-label="`${item.status === 'failed' ? '重试附件' : item.kind === 'image' ? '预览图片' : openDocument ? '预览附件' : '下载附件'} ${item.name}`" :disabled="loading || item.status === 'uploading' || item.status === 'loading'" @click="open">
      <img v-if="image" :src="image" :alt="item.name" />
      <el-icon v-else :size="24"><component :is="item.status === 'failed' ? RefreshRight : typeIcon" /></el-icon>
      <span class="attachment-name">{{ item.name }}</span>
      <span v-if="item.status || loading || error" class="attachment-status">{{ item.status === 'failed' ? '点击重试' : item.status === 'uploading' ? '处理中…' : item.status === 'loading' || loading ? '加载中…' : '读取失败' }}</span>
      <span v-if="item.error || error" class="attachment-error">{{ item.error || error }}</span>
    </button>
    <el-button v-if="removable" class="attachment-remove" circle size="small" :disabled="disabled" :aria-label="`移除附件 ${item.name}`" :title="`移除 ${item.name}`" @click.stop="emit('remove', item.id)"><el-icon><Close /></el-icon></el-button>
    <AttachmentImagePreview v-if="preview" :open="preview" :name="item.name" :src="image" :error="error" :downloading="loading" @close="preview = false" @download="download" />
  </div>
</template>
<style scoped lang="scss">
.attachment-card {
  position: relative; flex: 0 0 80px; width: 80px; height: 80px; border: 1px solid var(--line); border-radius: 10px; background: var(--surface-muted);
  &.failed { border-color: var(--el-color-danger-light-5); }
  .attachment-open { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px; width: 100%; height: 100%; border: 0; padding: 6px; background: transparent; color: var(--text-muted); cursor: pointer; border-radius: inherit; overflow: hidden; position: relative; img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; } &:disabled { cursor: default; } }
  .attachment-name { width: 100%; font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; z-index: 1; }
  &:has(img) .attachment-name { align-self: stretch; position: absolute; bottom: 0; left: 0; padding: 2px 5px; box-sizing: border-box; color: #fff; background: #0008; }
  .attachment-status { font-size: 10px; }
  &.failed {
    flex-basis: 144px; width: 144px; height: auto; min-height: 80px;
    .attachment-open { padding-inline: 18px; }
    .attachment-error { font-size: 11px; line-height: 1.4; overflow-wrap: anywhere; color: var(--el-color-danger); }
  }
  .attachment-remove { position: absolute; right: 2px; top: 2px; width: 21px; height: 21px; padding: 2px; opacity: 0; background: var(--surface); transition: opacity .12s; }
  &:hover .attachment-remove, &:focus-within .attachment-remove { opacity: 1; }
  @media (hover: none) { .attachment-remove { opacity: 1; } }
}
</style>
