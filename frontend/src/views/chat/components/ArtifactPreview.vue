<script setup lang="ts">
import { ref, watch } from 'vue'
import { readToolArtifact } from '@/api/tools'
import type { ToolArtifact } from '@/types/tools'
import AttachmentImagePreview from './AttachmentImagePreview.vue'

/** The selected generated image and its current original download state. */
const props = defineProps<{ item: ToolArtifact; downloading: boolean }>()
/** The message owns closing and saving the original file. */
const emit = defineEmits<{ close: []; download: [item: ToolArtifact] }>()
const src = ref('')
const error = ref('')
const mediaTypes: Record<string, string> = { png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif', webp: 'image/webp' }

watch(() => props.item, async (item, _, onCleanup) => {
  let stale = false
  onCleanup(() => { stale = true })
  src.value = ''; error.value = ''
  try {
    if (item.size > 20 * 1024 * 1024) throw new Error('图片超过 20 MB 预览上限')
    const blob = await readToolArtifact(item)
    if (stale) return
    const reader = new FileReader()
    reader.onload = () => { if (!stale) src.value = String(reader.result) }
    reader.onerror = () => { if (!stale) error.value = '图片读取失败' }
    reader.readAsDataURL(new Blob([blob], { type: mediaTypes[item.name.split('.').at(-1)?.toLowerCase() ?? ''] }))
  } catch (failure) {
    if (!stale) error.value = String(failure)
  }
}, { immediate: true })
</script>

<template>
  <AttachmentImagePreview :open="true" :name="item.name" :src="src" :error="error" :downloading="downloading"
    @close="emit('close')" @download="emit('download', item)" />
</template>
