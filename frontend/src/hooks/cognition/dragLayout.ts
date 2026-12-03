import { D3ForceLayout } from '@antv/layout'
import { graphNodeRadius } from './graphNodeMetrics.ts'
import type { GraphLayoutInput, GraphLayoutOutput } from './graphWorkerTypes'

/** Bounded local spring simulation retains distant nodes and the user's dragged position. */
export function createDragLayout(data: GraphLayoutInput, id: string) {
  const neighbors = new Map(data.nodes.map(node => [node.id, new Set<string>()]))
  for (const edge of data.edges) { neighbors.get(edge.source)?.add(edge.target); neighbors.get(edge.target)?.add(edge.source) }
  const distance = new Map<string, number>([[id, 0]])
  let frontier = [id]
  for (let depth = 1; depth <= 2; depth++) {
    const next: string[] = []
    for (const parent of frontier) for (const child of neighbors.get(parent) ?? []) if (!distance.has(child)) { distance.set(child, depth); next.push(child) }
    frontier = next
  }
  const original = new Map(data.nodes.map(node => [node.id, node]))
  const radii = new Map(data.nodes.map(node => [node.id, graphNodeRadius(node.name)]))
  const anchorStrength = (nodeId: string): number => distance.get(nodeId) === 1 ? 0.025 : 0.12
  const layout = new D3ForceLayout({ center: false, linkDistance: 160, nodeStrength: -180, theta: 0.9, velocityDecay: 0.5,
    x: { x: node => original.get(node.id)?.x ?? 0, strength: node => anchorStrength(node.id) },
    y: { y: node => original.get(node.id)?.y ?? 0, strength: node => anchorStrength(node.id) },
    collide: { radius: node => radii.get(node.id) ?? 48, strength: 1, iterations: 4 } })
  const completed = layout.execute({ ...data, nodes: data.nodes.map(node => node.id === id || !distance.has(node.id) ? { ...node, fx: node.x ?? 0, fy: node.y ?? 0 } : node) })
  layout.stop()
  /** Reheat only when pointer coordinates change, keeping the dragged node exactly pinned. */
  function move(x: number, y: number): void {
    layout.setFixedPosition(id, [x, y])
    for (const node of layout.nodes()) if (!distance.has(String(node.id)) && Math.hypot(node.x! - x, node.y! - y) < (radii.get(id) ?? 48) + (radii.get(String(node.id)) ?? 48) + 24) {
      distance.set(String(node.id), 3); layout.setFixedPosition(node.id, null)
    }
    layout.setAlpha(0.45)
  }
  /** Advance a small batch so the worker can process new pointer messages between frames. */
  function step(iterations = 4): NonNullable<GraphLayoutOutput['positions']> {
    layout.tick(iterations)
    const positions: NonNullable<GraphLayoutOutput['positions']> = {}
    layout.forEachNode(node => { if (node.id !== id && distance.has(String(node.id))) positions[node.id] = { x: node.x, y: node.y } })
    return positions
  }
  /** Finish with collision-only ticks so anchor attraction cannot keep labels intersecting. */
  function settle(): NonNullable<GraphLayoutOutput['positions']> { layout.setAlpha(0); return step(24) }
  /** Release D3 timers and complete the manually advanced official layout lifecycle. */
  function destroy(): void { layout.simulation.on('end')?.call(layout.simulation); void completed.catch(() => {}); layout.destroy() }
  return { move, step, settle, destroy }
}
