import { onBeforeUnmount, onMounted, ref, watch, type Ref } from 'vue'
import type { Graph, GraphData, IElementEvent, IElementDragEvent } from '@antv/g6'
import type { GraphView } from '@/types/cognition'
import type { GraphLayoutOutput } from './graphWorkerTypes'
import { GRAPH_NODE_FONT, GRAPH_NODE_SIZE } from './graphNodeMetrics'
import { useGraphDrag } from './useGraphDrag'
import { entityLabel } from './entityLabels'
import { useSettingsStore } from '@/stores/settings'

/** Module-local canvas input; selection remains owned by the workspace. */
interface CanvasInput { host: Ref<HTMLElement | undefined>; data: () => GraphView; selected: () => string | undefined; select: (id: string) => void; wheelZoom: () => boolean; enabled?: () => boolean }
/** Read-only canvas coordinates support parent integration and interaction verification. */
export interface CanvasSnapshot { zoom: number; settling: boolean; markerSize: number; nodes: { id: string; name: string; x: number; y: number }[]; edges: { id: string; x: number; y: number }[] }
/** Own one G6 canvas, cancellable layout worker and retained viewport. */
export function useCanvasGraph(input: CanvasInput) {
  const settings = useSettingsStore()
  /** Use the same graph identity for drawing and label collision measurements. */
  const nodeLabel = (node: GraphView['entities'][number]): string => entityLabel(node, settings.settings?.personas)
  const zoom = ref(0.6), loading = ref(false), error = ref('')
  let graph: Graph | undefined, worker: Worker | undefined, resize: ResizeObserver | undefined, theme: MutationObserver | undefined
  let ready = false
  let disposed = false, revision = 0, topology = '', selected = ''
  let positions: NonNullable<GraphLayoutOutput['positions']> = {}
  let queue = Promise.resolve()
  const drag = useGraphDrag({ graph: () => graph, data: input.data, nodeLabel, positions: value => Object.assign(positions, value), error: message => { error.value = message } })
  /** Serialize canvas mutations while allowing obsolete worker calculations to be discarded. */
  function enqueue(action: () => Promise<void>): void {
    queue = queue.then(async () => { if (!disposed) await action() }).catch(reason => { if (!disposed) { error.value = String(reason); loading.value = false } })
  }
  /** Resolve the active theme without observing canvas DOM mutations. */
  function colors(): { text: string; surface: string; stroke: string; primary: string } {
    const style = getComputedStyle(document.documentElement)
    return { text: style.getPropertyValue('--text-primary').trim() || '#303133', surface: style.getPropertyValue('--surface').trim() || '#fff', stroke: style.getPropertyValue('--graph-stroke').trim() || '#999', primary: style.getPropertyValue('--el-color-primary').trim() || '#409eff' }
  }
  /** Map lightweight DTOs to G6 data; coordinates survive label and provenance updates. */
  function data(): GraphData {
    const value = input.data()
    const groups = new Map<string, typeof value.relations>()
    for (const edge of value.relations) { const key = JSON.stringify([edge.subject_id, edge.object_id].sort()); const group = groups.get(key) ?? []; group.push(edge); groups.set(key, group) }
    const edges: NonNullable<GraphData['edges']> = []
    for (const group of groups.values()) group.forEach((edge, index) => edges.push({ id: edge.id, source: edge.subject_id, target: edge.object_id, type: group.length > 1 ? 'quadratic' : 'line', data: { label: edge.predicate }, style: { curveOffset: (index - (group.length - 1) / 2) * 32 * (edge.subject_id < edge.object_id ? 1 : -1), loopDist: 50 + index * 24 } }))
    return { nodes: value.entities.map(node => ({ id: node.id, data: { label: nodeLabel(node) }, style: positions[node.id] })), edges }
  }
  /** Theme changes redraw styles without running layout or resetting pan/zoom. */
  async function paint(): Promise<void> {
    if (!graph || graph.destroyed) return
    const palette = colors()
    graph.setNode({ style: { size: GRAPH_NODE_SIZE, fill: palette.stroke, stroke: palette.stroke, lineWidth: 1.5, increasedLineWidthForHitTesting: 12, labelText: datum => String(datum.data?.label ?? ''), labelFill: palette.text, labelPlacement: 'bottom', labelOffsetY: 8, labelFontSize: 12, labelFontFamily: GRAPH_NODE_FONT, labelWordWrap: true, labelMaxLines: 1, labelMaxWidth: 160 }, state: { selected: { fill: palette.primary, stroke: palette.primary, lineWidth: 3 }, active: { fill: palette.primary, stroke: palette.primary, lineWidth: 2 } } })
    graph.setEdge({ style: { stroke: palette.stroke, lineWidth: 1, increasedLineWidthForHitTesting: 12, endArrow: true, labelText: datum => String(datum.data?.label ?? ''), labelFill: palette.text, labelFontSize: 11, labelBackground: true, labelBackgroundFill: palette.surface, labelAutoRotate: true }, state: { selected: { stroke: palette.primary, lineWidth: 3 }, active: { stroke: palette.primary, lineWidth: 2 } } })
    await graph.draw(); ready = true
  }
  /** Apply only the changed selection rather than redrawing the complete graph. */
  async function selection(): Promise<void> {
    if (!graph) return
    const ids = new Set([...input.data().entities, ...input.data().relations].map(item => item.id))
    const next = input.selected() ?? '', states: Record<string, string[]> = {}
    if (selected && ids.has(selected)) states[selected] = []
    if (next && ids.has(next)) states[next] = ['selected']
    selected = next
    if (Object.keys(states).length) await graph.setElementState(states, false)
  }
  /** A topology-only key prevents extraction polling and detail edits from moving nodes. */
  function structure(): string { return JSON.stringify([input.data().entities.map(node => node.id).sort(), input.data().relations.map(edge => [edge.id, edge.subject_id, edge.object_id]).sort()]) }
  /** Replace stale workers immediately; worker failures stay visible and can be retried. */
  function layout(force = false): void {
    const key = structure()
    if (!graph || (!force && key === topology)) {
      if (drag.active()) return
      if (graph) enqueue(async () => { graph!.setData(data()); await paint(); await selection() })
      return
    }
    drag.cancel(); topology = key; worker?.terminate(); worker = undefined
    const current = ++revision
    error.value = ''; loading.value = input.data().entities.length > 0
    if (!input.data().entities.length) { enqueue(async () => { graph!.setData({ nodes: [], edges: [] }); await graph!.draw() }); return }
    worker = new Worker(new URL('./graph.worker.ts', import.meta.url), { type: 'module' })
    /** Keep a failed graph retryable without falling back to blocking main-thread layout. */
    const fail = (message: string): void => { if (disposed || current !== revision) return; error.value = message; loading.value = false; topology = ''; worker?.terminate(); worker = undefined }
    worker.onerror = event => fail(event.message || '图谱布局计算失败，请重新布局')
    worker.onmessage = (event: MessageEvent<GraphLayoutOutput>): void => {
      if (disposed || current !== revision) return
      if (event.data.error || !event.data.positions) { fail(event.data.error || '图谱布局没有返回坐标'); return }
      positions = event.data.positions
      worker?.terminate(); worker = undefined
      enqueue(async () => {
        if (current !== revision) return
        graph!.setData(data()); await paint(); await graph!.zoomTo(0.6, false); await graph!.fitCenter(false); zoom.value = graph!.getZoom(); await selection(); loading.value = false
      })
    }
    worker.postMessage({ nodes: input.data().entities.map(node => ({ id: node.id, name: nodeLabel(node) })), edges: input.data().relations.map(edge => ({ id: edge.id, source: edge.subject_id, target: edge.object_id })) })
  }
  /** Explicit controls preserve the current center and clamp accidental extreme zoom. */
  function scale(delta: number): void { enqueue(async () => { if (!graph) return; await graph.zoomTo(Math.max(0.05, Math.min(4, graph.getZoom() + delta)), false); zoom.value = graph.getZoom() }) }
  /** Fit is a deliberate user action; initial rendering always uses 60 percent. */
  function fit(): void { enqueue(async () => { if (!graph) return; await graph.fitView(undefined, false); zoom.value = graph.getZoom() }) }
  /** Read viewport coordinates without exposing mutable G6 internals. */
  function snapshot(): CanvasSnapshot {
    const current = graph
    if (!current || !ready || loading.value || current.destroyed) return { zoom: zoom.value, settling: drag.active(), markerSize: GRAPH_NODE_SIZE, nodes: [], edges: [] }
    const nodes = input.data().entities.map(node => { const point = current.getElementPosition(node.id), screen = current.getViewportByCanvas(point); return { id: node.id, name: node.name, x: screen[0], y: screen[1] } })
    const lookup = new Map(nodes.map(node => [node.id, node]))
    return { zoom: current.getZoom(), settling: drag.active(), markerSize: GRAPH_NODE_SIZE, nodes, edges: input.data().relations.map(edge => { const source = lookup.get(edge.subject_id)!, target = lookup.get(edge.object_id)!; return { id: edge.id, x: (source.x + target.x) / 2, y: (source.y + target.y) / 2 } }) }
  }
  /** Mount G6 only when selected as the compatibility renderer. */
  async function mount(): Promise<void> {
    try {
      const { Graph, NodeEvent, EdgeEvent, GraphEvent } = await import('@antv/g6')
      if (disposed || !input.host.value) return
      const host = input.host.value
      graph = new Graph({
        container: host, width: host.clientWidth || 840, height: host.clientHeight || 650,
        animation: false, autoResize: false, zoomRange: [0.05, 4],
        behaviors: [
          'drag-canvas',
          { type: 'zoom-canvas', enable: input.wheelZoom, preventDefault: false },
          'drag-element',
          { type: 'hover-activate', degree: 1 },
        ],
      })
      graph.on<IElementEvent>(NodeEvent.CLICK, event => input.select(event.target.id))
      graph.on<IElementEvent>(EdgeEvent.CLICK, event => input.select(event.target.id))
      graph.on(GraphEvent.AFTER_TRANSFORM, () => { if (graph && ready && !graph.destroyed) zoom.value = graph.getZoom() })
      graph.on<IElementDragEvent>(NodeEvent.DRAG_START, event => drag.start(event.target.id))
      graph.on<IElementDragEvent>(NodeEvent.DRAG, () => drag.move())
      graph.on<IElementDragEvent>(NodeEvent.DRAG_END, () => drag.end())
      resize = new ResizeObserver(() => { if (host.clientWidth && host.clientHeight && graph && ready && !graph.destroyed) graph.resize(host.clientWidth, host.clientHeight) })
      resize.observe(host)
      theme = new MutationObserver(() => enqueue(paint)); theme.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'data-theme', 'style'] })
      layout()
    } catch (reason) { error.value = String(reason); loading.value = false }
  }
  onMounted(() => { if (input.enabled?.() ?? true) void mount() })
  watch(() => input.enabled?.() ?? true, enabled => { if (enabled) void mount() }, { flush: 'post' })
  watch(input.data, () => layout(), { deep: false })
  watch(input.selected, () => enqueue(selection))
  onBeforeUnmount(() => { disposed = true; revision++; drag.cancel(); worker?.terminate(); resize?.disconnect(); theme?.disconnect(); graph?.destroy(); graph = undefined })
  return { zoom, loading, error, scale, fit, snapshot, reset: () => layout(true) }
}
