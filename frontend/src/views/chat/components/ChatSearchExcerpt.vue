<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

/** Server excerpt and the submitted keyword it matched. */
const props = defineProps<{ text: string; keyword: string }>()

const parts = computed(() => {
  if (!props.keyword) return [props.text]
  const literal = props.keyword.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return props.text.split(new RegExp(`(${literal})`, 'gi'))
})
const excerpt = ref<HTMLElement | null>(null)
const probe = ref<HTMLElement | null>(null)
const omittedPrefix = ref(false)
const visibleParts = computed(() => omittedPrefix.value ? ['…', ...parts.value.slice(1)] : parts.value)
let observer: ResizeObserver | undefined

/** Measure the original excerpt even after the visible excerpt has been shortened. */
function updateVisibleMatch(): void {
  const source = probe.value
  const firstMatch = source?.querySelector('.probe-match')
  if (!source?.clientWidth || !firstMatch) {
    omittedPrefix.value = false
    return
  }
  const clip = source.getBoundingClientRect()
  const range = document.createRange()
  range.selectNodeContents(firstMatch)
  const fragments = Array.from(range.getClientRects())
  omittedPrefix.value = !fragments.length || fragments.some(rect => rect.bottom > clip.bottom + 0.5)
}

watch(parts, updateVisibleMatch, { flush: 'post' })
onMounted(() => {
  updateVisibleMatch()
  if (excerpt.value) {
    observer = new ResizeObserver(updateVisibleMatch)
    observer.observe(excerpt.value)
  }
})
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
  <div ref="excerpt" class="search-excerpt">
    <p class="excerpt"><template v-for="(part, index) in visibleParts" :key="index"><mark v-if="index % 2">{{ part }}</mark><template v-else>{{ part }}</template></template></p>
    <p v-if="parts.length > 1 && parts[0]" ref="probe" class="excerpt excerpt-probe" aria-hidden="true"><template v-for="(part, index) in parts" :key="index"><span v-if="index % 2" class="probe-match">{{ part }}</span><template v-else>{{ part }}</template></template></p>
  </div>
</template>

<style scoped lang="scss">
.search-excerpt { position: relative; margin: 6px 0; }
.excerpt {
  margin: 0; font-size: 13px; line-height: 1.5; white-space: pre-wrap; overflow-wrap: anywhere;
  display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; overflow: hidden; max-height: 4.5em;
}
.excerpt-probe { position: absolute; inset: 0 0 auto; visibility: hidden; pointer-events: none; }
mark { background: var(--el-color-warning-light-7); color: var(--text-primary); }
@media (max-width: 767px) {
  .excerpt { font-size: 14px; }
  mark { background: var(--mobile-selection); border-radius: 3px; }
}
</style>
