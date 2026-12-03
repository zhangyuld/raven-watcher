<script setup lang="ts">
import { computed, inject, onBeforeUnmount, ref } from 'vue'
import { Document, Download, Files } from '@element-plus/icons-vue'
import { readToolArtifact } from '@/api/tools'
import type { ToolArtifact } from '@/types/tools'
import ArtifactPreview from './ArtifactPreview.vue'
import { attachmentPreviewKey } from './attachmentPreviewContext'
/** Host-issued generated files belonging to one assistant message. */
const props = defineProps<{ items: ToolArtifact[]; generating?: boolean }>()
const images = computed(() => props.items.filter(isImage))
const documents = computed(() => props.items.filter(item => !isImage(item)))
/** Recognize raster files supported by the chat image viewer. */
function isImage(item: ToolArtifact): boolean {
  return /\.(png|jpe?g|gif|webp)$/i.test(item.name)
}
const visibleLimit = 3
const expanded = ref(false)
const remaining = computed(() => Math.max(0, documents.value.length - visibleLimit))
const visibleItems = computed(() => props.generating ? [] : documents.value.slice(0, expanded.value ? undefined : visibleLimit))
/** Download and preview state is local to this message. */
const loading = ref('')
const error = ref('')
const openDocument = inject(attachmentPreviewKey, null)
let disposed = false
const urls = new Set<string>()
/** Download an immutable generated file after an explicit click. */
async function open(item: ToolArtifact): Promise<void> {
  loading.value = item.id
  error.value = ''
  try {
    const content = await readToolArtifact({ id: item.id })
    if (disposed) return
    const url = URL.createObjectURL(content)
    urls.add(url)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = item.name
    anchor.click()
    setTimeout(() => { URL.revokeObjectURL(url); urls.delete(url) }, 10000)
  } catch (reason) {
    error.value = String(reason)
  } finally {
    loading.value = ''
  }
}
/** Open generated documents in the workspace sidebar. */
function openPreview(item: ToolArtifact): void {
  if (openDocument) openDocument({ source: 'artifact', id: item.id, name: item.name })
  else void open(item)
}
onBeforeUnmount(() => { disposed = true; urls.forEach(url => URL.revokeObjectURL(url)); urls.clear() })
</script>
<template>
  <ArtifactPreview v-if="!generating && images.length" :items="images" />
  <section v-if="documents.length || generating && items.length" class="message-artifacts" aria-label="生成文件">
    <header class="artifact-heading">
      <el-icon aria-hidden="true"><Files /></el-icon>
      <strong>{{ generating ? '正在生成文件…' : `生成了 ${documents.length} 个文件` }}</strong>
    </header>
    <ul v-if="visibleItems.length" class="artifact-list">
      <li v-for="item in visibleItems" :key="item.id" class="artifact">
        <button type="button" class="artifact-name" :title="item.name" :aria-label="`预览 ${item.name}`" @click="openPreview(item)">
          <el-icon aria-hidden="true"><Document /></el-icon>
          <span>{{ item.name }}</span>
        </button>
        <el-button text type="primary" :icon="Download" :title="`下载 ${item.name}`" :aria-label="`下载 ${item.name}`"
          :loading="loading === item.id" :disabled="!!loading && loading !== item.id" @click="open(item)" />
      </li>
    </ul>
    <button v-if="!generating && remaining" type="button" class="artifact-more" :aria-expanded="expanded" @click="expanded = !expanded">
      {{ expanded ? '收起文件' : `再显示 ${remaining} 个文件` }}
    </button>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
  </section>
</template>
<style scoped lang="scss">
.message-artifacts {
  margin-top: 12px;
  border: 1px solid var(--line);
  border-radius: 12px;
  overflow: hidden;
  background: var(--el-fill-color-blank);
  .artifact-heading, .artifact-more { background: var(--el-fill-color-light); }
  .artifact-heading { display: flex; align-items: center; gap: 8px; padding: 9px 12px; }
  .artifact-list { margin: 0; padding: 0; list-style: none; }
  .artifact { display: flex; align-items: center; gap: 8px; padding: 3px 8px 3px 12px; border-top: 1px solid var(--line); }
  .artifact-name, .artifact-more {
    border: 0;
    color: inherit;
    font: inherit;
    text-align: start;
    cursor: pointer;
    &:hover, &:focus-visible { color: var(--el-color-primary); }
  }
  .artifact-name {
    display: flex;
    flex: 1;
    align-items: center;
    gap: 8px;
    min-width: 0;
    padding: 4px 0;
    background: transparent;
    .el-icon { flex: none; }
    span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  }
  .artifact-more { width: 100%; padding: 7px 12px; border-top: 1px solid var(--line); font-size: 13px; }
  .error { margin: 6px 12px; }
}
</style>
