import { D3ForceLayout } from '@antv/layout'
import type { GraphLayoutInput, GraphLayoutOutput } from './graphWorkerTypes'
import { graphNodeRadius } from './graphNodeMetrics.ts'

/** Compute official AntV forces in a worker; quadtree repulsion and collision avoid all-pairs checks. */
export async function canvasLayout(data: GraphLayoutInput): Promise<NonNullable<GraphLayoutOutput['positions']>> {
  // Leave extra space between labels when the graph is first shown at 60% zoom.
  const radii = new Map(data.nodes.map(node => [node.id, graphNodeRadius(node.name) + 6]))
  const layout = new D3ForceLayout({ linkDistance: 160, nodeStrength: -360, theta: 0.9, collide: { radius: node => radii.get(node.id) ?? 48, strength: 1, iterations: 4 } })
  try {
    const completed = layout.execute(data)
    layout.stop().tick(260)
    // Let collision resolve without link attraction before publishing the first frame.
    layout.setAlpha(0)
    layout.tick(36)
    // Manual worker ticks bypass D3's display timer; notify its normal completion hook after syncing positions.
    layout.simulation.on('end')?.call(layout.simulation)
    await completed
    const positions: NonNullable<GraphLayoutOutput['positions']> = {}
    layout.forEachNode(node => { positions[node.id] = { x: node.x, y: node.y } })
    return positions
  } finally { layout.destroy() }
}
