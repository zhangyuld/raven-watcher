import type { Graph } from '@antv/g6'
import type { GraphView } from '@/types/cognition'
import type { GraphDragOutput, GraphLayoutOutput } from './graphWorkerTypes'

/** Module-local drag lifecycle keeps renderer mutations and persisted display positions aligned. */
interface GraphDragOptions { graph: () => Graph | undefined; data: () => GraphView; nodeLabel: (node: GraphView['entities'][number]) => string; positions: (value: NonNullable<GraphLayoutOutput['positions']>) => void; error: (message: string) => void }
/** Own a cancellable spring worker and render at most one pending neighbor frame. */
export function useGraphDrag(options: GraphDragOptions) {
  let worker: Worker | undefined, dragged = '', generation = 0, raf = 0, moveRaf = 0, applying = false
  let pending: GraphDragOutput | undefined
  /** Cancel frames on a new drag, topology change, relayout or component unmount. */
  function cancel(): void { generation++; worker?.terminate(); worker = undefined; dragged = ''; pending = undefined; cancelAnimationFrame(raf); cancelAnimationFrame(moveRaf); raf = 0; moveRaf = 0 }
  /** Coalesce incoming worker frames instead of accumulating Canvas draw requests. */
  function schedule(): void { if (!raf && !applying) raf = requestAnimationFrame(() => { raf = 0; void apply() }) }
  /** Update coordinates through G6 so connected edges follow without rebuilding the graph. */
  async function apply(): Promise<void> {
    const graph = options.graph(), value = pending, current = generation
    pending = undefined
    if (!graph || graph.destroyed || !value?.positions) return
    applying = true
    try {
      options.positions(value.positions)
      await graph.translateElementTo(Object.fromEntries(Object.entries(value.positions).map(([id, point]) => [id, [point.x, point.y] as [number, number]])), false)
      if (value.done && current === generation) { worker?.terminate(); worker = undefined; dragged = '' }
    } catch (error) { if (current === generation && !graph.destroyed) { options.error(String(error)); cancel() } }
    finally { applying = false; if (pending) schedule() }
  }
  /** Capture the current layout once, retaining every distant node as a fixed collision boundary. */
  function start(id: string): void {
    cancel()
    const graph = options.graph()
    if (!graph || graph.destroyed) return
    dragged = id
    const current = generation, data = options.data()
    worker = new Worker(new URL('./graphDrag.worker.ts', import.meta.url), { type: 'module' })
    worker.onmessage = (event: MessageEvent<GraphDragOutput>): void => {
      if (current !== generation) return
      if (event.data.error) { options.error(event.data.error); cancel(); return }
      pending = event.data; schedule()
    }
    worker.onerror = event => { if (current === generation) { options.error(event.message || '关联节点调整失败，可重新拖动'); cancel() } }
    worker.postMessage({ type: 'start', id, data: { nodes: data.entities.map(node => { const point = graph.getElementPosition(node.id); return { id: node.id, name: options.nodeLabel(node), x: point[0], y: point[1] } }), edges: data.relations.map(edge => ({ id: edge.id, source: edge.subject_id, target: edge.object_id })) } })
  }
  /** Read after G6's native drag handler has updated the pointer-controlled node. */
  function send(release: boolean): void {
    const graph = options.graph()
    if (!graph || graph.destroyed || !dragged || !worker) return
    const point = graph.getElementPosition(dragged)
    options.positions({ [dragged]: { x: point[0], y: point[1] } })
    worker.postMessage({ type: release ? 'release' : 'move', x: point[0], y: point[1] })
  }
  /** Send at most one pointer position per browser frame. */
  function move(): void { if (!moveRaf) moveRaf = requestAnimationFrame(() => { moveRaf = 0; send(false) }) }
  /** Keep the dropped node pinned while neighbors finish their bounded relaxation. */
  function end(): void { cancelAnimationFrame(moveRaf); moveRaf = requestAnimationFrame(() => { moveRaf = 0; send(true) }) }
  return { start, move, end, cancel, active: () => Boolean(worker) }
}
