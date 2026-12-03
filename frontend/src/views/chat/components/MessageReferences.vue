<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Link } from '@element-plus/icons-vue'
import { openSource } from '@/api/desktop/shell'
import { sourceUrl } from '@/views/chat/utils/markdown'
import MessageCitations from '@/views/knowledge/components/MessageCitations.vue'
import type { WebSource } from '@/types/chat'
import type { KnowledgeCitation } from '@/types/knowledge'
/** Keep observed web and local evidence together in a message-local popover. */
const props = defineProps<{ sources: WebSource[]; citations: KnowledgeCitation[] }>()
/** Keep the time controls visible while the teleported source popover is open. */
const emit = defineEmits<{ visible: [value: boolean] }>()
const visible = ref(false)
watch(visible, value => emit('visible', value))
const error = ref('')
/** Display safe URLs as title links; legacy sources without a title fall back to their domain. */
const links = computed(() => props.sources.flatMap(source => {
  const url = sourceUrl(source.url)
  return url ? [{ ...source, url, label: source.title?.trim() || new URL(url).hostname }] : []
}))
/** Validate observed web links before forwarding an explicit click to the desktop bridge. */
async function open(url: string): Promise<void> {
  const safe = sourceUrl(url)
  if (!safe) { error.value = '来源链接无效'; return }
  try { await openSource(safe); error.value = '' } catch (reason) { error.value = String(reason) }
}
</script>
<template>
  <el-popover v-if="links.length || citations.length" v-model:visible="visible" trigger="click" placement="top-start" :width="360" :popper-style="{ maxWidth: 'calc(100vw - 24px)' }" popper-class="message-references-popover">
    <template #reference><el-button class="references-trigger" text size="small" title="参考来源" :aria-label="`参考来源 ${links.length + citations.length}`"><el-icon><Link /></el-icon><span>{{ links.length + citations.length }}</span></el-button></template>
    <section class="message-references">
      <h4>参考来源</h4>
      <ul v-if="links.length" class="reference-content"><li v-for="source in links" :key="source.url" class="web-reference"><a :href="source.url" rel="noopener noreferrer" :title="source.url" @click.prevent="open(source.url)">{{ source.label }}</a></li></ul>
      <MessageCitations :citations="citations" />
      <p v-if="error" class="error">{{ error }}</p>
    </section>
  </el-popover>
</template>
<style scoped lang="scss">
.references-trigger { display: inline-flex; margin: 0; padding: 2px 4px; height: 24px; color: var(--text-muted); font-size: 12px; gap: 4px; }
.message-references { max-height: min(360px, 50dvh); overflow-y: auto; font-size: 12px; h4 { font-weight: 500; margin: 0 0 8px; color: var(--text-muted); } ul { margin: 0; padding-left: 20px; } .web-reference { margin: 6px 0; a { color: var(--el-color-primary); text-decoration: none; overflow-wrap: anywhere; &:hover, &:focus-visible { text-decoration: underline; } } } }
</style>
