<script setup lang="ts">
import { onBeforeUnmount, reactive, ref, watch } from 'vue'
import { Download } from '@element-plus/icons-vue'
import { readToolArtifact } from '@/api/tools'
import type { ToolArtifact } from '@/types/tools'

/** Images belonging to one generated reply, in output order. */
const props = defineProps<{ items: ToolArtifact[] }>()

/** Thumbnail request state and the reusable URL for its original image. */
interface Thumbnail {
  url: string
  error: string
  controller?: AbortController
}
/** A snapshot of loaded images keeps viewer indexes stable while requests complete. */
interface ViewerImage { item: ToolArtifact; url: string }

const thumbnails = reactive<Record<string, Thumbnail>>({})
const gallery = ref<ViewerImage[]>([])
const initialIndex = ref(0)
const activeIndex = ref(0)

/** Abort the request and release the URL when its thumbnail is removed. */
function release(id: string): void {
  const current = thumbnails[id]
  current?.controller?.abort()
  if (current?.url) URL.revokeObjectURL(current.url)
  delete thumbnails[id]
}

/** Load an authenticated image and ignore results from superseded requests. */
async function load(item: ToolArtifact): Promise<void> {
  release(item.id)
  const controller = new AbortController()
  thumbnails[item.id] = { url: '', error: '', controller }
  try {
    const blob = await readToolArtifact({ id: item.id, signal: controller.signal })
    if (!controller.signal.aborted) thumbnails[item.id].url = URL.createObjectURL(blob)
  } catch (error) {
    if (!controller.signal.aborted) thumbnails[item.id].error = String(error)
  } finally {
    if (!controller.signal.aborted) thumbnails[item.id].controller = undefined
  }
}

watch(() => props.items, items => {
  const ids = new Set(items.map(item => item.id))
  for (const id of Object.keys(thumbnails)) {
    if (!ids.has(id)) {
      if (gallery.value.some(entry => entry.item.id === id)) gallery.value = []
      release(id)
    }
  }
  for (const item of items) {
    if (!thumbnails[item.id]) void load(item)
  }
}, { immediate: true })

/** Open the clicked image and navigate the other currently loaded images. */
function open(item: ToolArtifact): void {
  const available = props.items.flatMap(candidate => {
    const entry = thumbnails[candidate.id]
    return entry?.url && !entry.error ? [{ item: candidate, url: entry.url }] : []
  })
  const index = available.findIndex(entry => entry.item.id === item.id)
  if (index < 0) return
  initialIndex.value = index
  activeIndex.value = index
  gallery.value = available
}

/** Download the original image currently selected in the viewer. */
function download(): void {
  const entry = gallery.value[activeIndex.value]
  if (!entry) return
  const anchor = document.createElement('a')
  anchor.href = entry.url
  anchor.download = entry.item.name
  anchor.click()
}

onBeforeUnmount(() => Object.keys(thumbnails).forEach(release))
</script>

<template>
  <ul class="generated-images" aria-label="生成的图片">
    <li v-for="item in items" :key="item.id" class="thumbnail">
      <button v-if="thumbnails[item.id]?.error" type="button" class="thumbnail-state" :title="thumbnails[item.id]?.error" @click="load(item)">
        图片加载失败，点击重试
      </button>
      <button v-else-if="thumbnails[item.id]?.url" type="button" class="thumbnail-button" :aria-label="`预览 ${item.name}`" @click="open(item)">
        <img :src="thumbnails[item.id].url" :alt="item.name" @error="thumbnails[item.id].error = '图片无法显示'" />
      </button>
      <span v-else class="thumbnail-state" role="status">正在加载图片…</span>
    </li>
  </ul>
  <el-image-viewer v-if="gallery.length" :url-list="gallery.map(entry => entry.url)" :initial-index="initialIndex"
    teleported hide-on-click-modal @switch="activeIndex = $event" @close="gallery = []">
    <el-button class="image-download" :icon="Download" aria-label="下载原图" @click="download">
      下载原图
    </el-button>
  </el-image-viewer>
</template>

<style scoped lang="scss">
.generated-images {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 12px 0 0;
  padding: 0;
  list-style: none;
  .thumbnail {
    width: min(100%, 216px);
    aspect-ratio: 4 / 3;
    overflow: hidden;
    border: 1px solid var(--line);
    border-radius: 10px;
    background: var(--el-fill-color-light);
  }
  .thumbnail-button, .thumbnail-state {
    display: grid;
    place-items: center;
    width: 100%;
    height: 100%;
    padding: 0;
    border: 0;
    background: transparent;
    color: var(--text-muted);
  }
  button { cursor: pointer; }
  img { width: 100%; height: 100%; object-fit: contain; }
}
.image-download {
  position: absolute;
  top: 24px;
  left: 24px;
}
</style>
