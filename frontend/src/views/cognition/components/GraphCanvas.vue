<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { FullScreen, Close } from '@element-plus/icons-vue'
import type { GraphView } from '@/types/cognition'
import { useCanvasGraph } from '@/hooks/cognition/useCanvasGraph'
import type { createPixiGraph } from '@/hooks/cognition/pixiGraphScene'
import { entityLabel } from '@/hooks/cognition/entityLabels'
import { useSettingsStore } from '@/stores/settings'
/** Complete graph with workspace-owned lazy detail selection. */
const props = defineProps<{ graph: GraphView; selectedId?: string; requestLoading?: boolean }>()
/** Canvas node and edge clicks open the existing detail drawer. */
const emit = defineEmits<{ select: [id: string] }>()
const host = ref<HTMLElement>()
const fullscreen = ref(false)
const fallback = ref(false), firstFrame = ref(true), pixiZoom = ref(0.6)
const settings = useSettingsStore()
let renderer: Awaited<ReturnType<typeof createPixiGraph>> | undefined
let disposed = false
/** Forward selection from either renderer to the existing detail panel. */
function select(id: string): void { emit('select', id) }
const legacy = useCanvasGraph({ host, data: () => props.graph, selected: () => props.selectedId, select, wheelZoom: () => fullscreen.value, enabled: () => fallback.value })
const zoom = computed(() => fallback.value ? legacy.zoom.value : pixiZoom.value)
const loading = computed(() => fallback.value ? legacy.loading.value : firstFrame.value)
const error = computed(() => fallback.value ? legacy.error.value : '')

/** Switch to the compatibility renderer after a WebGL or worker failure. */
function useFallback(): void {
  if (disposed || fallback.value) return
  renderer?.destroy()
  renderer = undefined
  fallback.value = true
}
/** Refresh data and label metadata without remounting the WebGL canvas. */
function refresh(): void {
  renderer?.replace(props.graph, node => entityLabel(node, settings.settings?.personas))
}
/** Route toolbar actions through the active renderer. */
function scale(delta: number): void { if (fallback.value) legacy.scale(delta); else renderer?.scale(delta) }
/** Fit the visible graph. */
function fit(): void { if (fallback.value) legacy.fit(); else renderer?.fit() }
/** Recompute graph positions explicitly. */
function reset(): void { if (fallback.value) legacy.reset(); else renderer?.reset() }
/** Parent consumers can inspect positions without changing graph data or layout. */
function snapshot() { return renderer?.snapshot() ?? legacy.snapshot() }
defineExpose({ snapshot })
watch(() => [props.graph, settings.settings?.personas] as const, refresh)
watch(() => props.selectedId, id => renderer?.select(id ?? ''))
/** Escape closes expanded canvas after overlays have been dismissed. */
function exitFullscreen(event: KeyboardEvent): void {
  if (event.key !== 'Escape' || !fullscreen.value || props.selectedId) return
  if ([...document.querySelectorAll('.el-overlay')].some(element => element.getClientRects().length)) return
  fullscreen.value = false
}
onMounted(async () => {
  window.addEventListener('keydown', exitFullscreen)
  try {
    const { createPixiGraph } = await import('@/hooks/cognition/pixiGraphScene')
    if (disposed || !host.value) return
    const scene = await createPixiGraph({ host: host.value, select, allowWheel: () => fullscreen.value,
      zoomChanged: value => { pixiZoom.value = value }, failed: useFallback })
    if (disposed || fallback.value) { scene.destroy(); return }
    renderer = scene
    refresh()
    renderer.select(props.selectedId ?? '')
    firstFrame.value = false
  } catch { useFallback() }
})
onBeforeUnmount(() => { disposed = true; renderer?.destroy(); window.removeEventListener('keydown', exitFullscreen) })
</script>
<template>
  <Teleport to="body" :disabled="!fullscreen">
    <section class="graph-view" :class="{ 'graph-fullscreen': fullscreen }" :aria-label="fullscreen ? '全屏知识图谱' : '知识图谱画布'">
      <div class="graph-toolbar">
        <p class="muted">点击节点或连线查看详情；拖动节点牵引邻近关联节点，松开后自动整理间距；拖动空白平移，滚轮缩放。</p>
        <el-button size="small" @click="scale(-0.2)">缩小</el-button><el-button size="small" @click="scale(0.2)">放大</el-button>
        <el-button size="small" @click="reset">重新布局</el-button><el-button size="small" @click="fit">适应全图</el-button>
        <span class="muted">{{ Math.round(zoom * 100) }}%</span>
        <el-button type="primary" size="small" :icon="fullscreen ? Close : FullScreen" :aria-pressed="fullscreen" @click="fullscreen = !fullscreen">{{ fullscreen ? '退出全屏' : '全屏' }}</el-button>
      </div>
      <p class="muted">当前图谱：{{ graph.entities.length }} 个实体 · {{ graph.relations.length }} 条关系</p>
      <p v-if="error" class="error" role="alert">{{ error }} <el-button size="small" @click="reset">重试布局</el-button></p>
      <div class="canvas-scroll" :aria-busy="loading || requestLoading">
        <div ref="host" class="canvas-host" aria-label="已确认知识图谱" />
        <div v-if="loading || requestLoading" class="canvas-status" role="status">{{ requestLoading ? '正在加载图谱…' : '正在计算图谱布局…' }}</div>
        <div v-else-if="!graph.entities.length" class="canvas-status">暂无匹配的有效实体。</div>
      </div>
    </section>
  </Teleport>
</template>
<style scoped lang="scss">
.graph-view {
  .graph-toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; p { flex: 1 1 320px; } .el-button + .el-button { margin-left: 0; } }
  .canvas-scroll { position: relative; overflow: hidden; border: 1px solid var(--line); border-radius: 8px; margin-top: 10px; }
  .canvas-host { width: 100%; height: clamp(340px, 60dvh, 900px); touch-action: none; }
  .canvas-status { position: absolute; inset: 0; display: grid; place-items: center; color: var(--text-muted); background: var(--surface); pointer-events: none; }
  &.graph-fullscreen { position: fixed; inset: 0; z-index: 2000; background: var(--surface); padding: 20px; display: flex; flex-direction: column;
    .canvas-scroll { flex: 1; min-height: 200px; }
    .canvas-host { height: 100%; }
  }
}
</style>
