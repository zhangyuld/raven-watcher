<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import MessageContent from './MessageContent.vue'
import type { MessageCapability } from '@/types/chat'
/** Fold the rendered user's text without truncating its persisted or editable value. */
const props = defineProps<{ text: string; capabilities?: MessageCapability[] }>()
/** Local disclosure and measured overflow are presentation-only state. */
const expanded = ref(false), overflowing = ref(false), area = ref<HTMLElement | null>(null)
let observer: ResizeObserver | undefined
const showToggle = computed(() => overflowing.value || expanded.value)
/** Measure actual wrapped lines, including width/font changes, rather than counting newline characters. */
function measure(): void {
  const element = area.value
  if (!element) return
  const height = parseFloat(getComputedStyle(element).lineHeight)
  overflowing.value = element.scrollHeight > height * 10 + 2
}
/** Reset disclosure for edited content and measure after Vue has rendered the full source. */
async function reset(): Promise<void> { expanded.value = false; await nextTick(); measure() }
watch(() => [props.text, props.capabilities], reset)
onMounted(() => { observer = new ResizeObserver(measure); if (area.value) observer.observe(area.value); measure() })
onUnmounted(() => observer?.disconnect())
</script>
<template>
  <div class="user-message-body">
    <div ref="area" class="user-text" :class="{ collapsed: !expanded }"><MessageContent class="content" :text="text" :capabilities="capabilities" /></div>
    <button v-if="showToggle" class="text-toggle" type="button" :aria-expanded="expanded" @click="expanded = !expanded">{{ expanded ? '收起' : '展开全文' }}</button>
  </div>
</template>
<style scoped lang="scss">
.user-message-body { line-height: var(--message-line-height, 1.85); .user-text { white-space: pre-wrap; user-select: text; overflow-wrap: anywhere; &.collapsed { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 10; max-height: calc(10em * var(--message-line-height, 1.85)); overflow: hidden; } } .text-toggle { display: block; padding: 8px 0 0; border: 0; background: transparent; color: var(--el-color-primary); cursor: pointer; font-size: 12px; } }
</style>
