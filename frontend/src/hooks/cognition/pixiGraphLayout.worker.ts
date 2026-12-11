import { forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY, type Simulation, type SimulationNodeDatum } from 'd3-force'
import { graphNodeRadius } from './graphNodeMetrics'
import type { GraphLayoutInput } from './graphWorkerTypes'
import type { GraphMotionInput, GraphMotionFrame, GraphPoint } from './pixiGraphTypes'

interface PhysicsNode extends SimulationNodeDatum { id: string; radius: number; anchorX: number; anchorY: number; fixed: boolean }
/** Graph force weights mapped to the layout's world-coordinate scale. */
const forceWeights = { center: 0.5, repulsion: 10, link: 1 } as const
let simulation: Simulation<PhysicsNode, undefined> | undefined
let timer: ReturnType<typeof setTimeout> | undefined
let nodes: PhysicsNode[] = [], pinned: PhysicsNode | undefined
let revision = 0, remaining = 0
let phase: 'layout' | 'drag' | 'release' = 'layout'
let target: GraphPoint | undefined

/** Advance a small batch and yield to pointer events before the next batch. */
function frame(): void {
  timer = undefined
  if (!simulation) return
  if (pinned && target) {
    pinned.fx = (pinned.fx ?? target.x) + (target.x - (pinned.fx ?? target.x)) * 0.32
    pinned.fy = (pinned.fy ?? target.y) + (target.y - (pinned.fy ?? target.y)) * 0.32
  }
  const steps = phase === 'layout' ? Math.min(remaining, 4) : 1
  simulation.tick(steps)
  if (phase !== 'drag') remaining -= steps
  const done = phase !== 'drag' && remaining === 0
  const positions = nodes.filter(node => !node.fixed).map(node => ({ id: node.id, x: node.x!, y: node.y! }))
  self.postMessage({ revision, positions, done } satisfies GraphMotionFrame)
  if (!done) timer = setTimeout(frame, 16)
}

/** Keep one manually advanced simulation for either graph layout or a local drag. */
function start(data: GraphLayoutInput, id?: string, boundary: string[] = []): void {
  simulation?.stop()
  const anchors = new Set(boundary)
  nodes = data.nodes.map(node => {
    const fixed = node.id === id || anchors.has(node.id)
    return {
      id: node.id, x: node.x, y: node.y, anchorX: node.x ?? 0, anchorY: node.y ?? 0, fixed,
      fx: fixed ? node.x : undefined, fy: fixed ? node.y : undefined, radius: Math.min(65, graphNodeRadius(node.name)),
    }
  })
  pinned = nodes.find(node => node.id === id)
  const dragging = !!pinned
  phase = dragging ? 'drag' : 'layout'
  target = pinned ? { x: pinned.x ?? 0, y: pinned.y ?? 0 } : undefined
  simulation = forceSimulation(nodes).stop()
    .alpha(dragging ? 0.18 : 1)
    .alphaTarget(dragging ? 0.18 : 0)
    .alphaDecay(dragging ? 0.09 : 0.035)
    .velocityDecay(dragging ? 0.62 : 0.38)
    .force('links', forceLink<PhysicsNode, { source: string; target: string }>(data.edges)
      .id(node => node.id).distance(115).strength(forceWeights.link * (dragging ? 0.075 : 0.18)))
    .force('charge', forceManyBody().strength(-forceWeights.repulsion * (dragging ? 7 : 12)).theta(0.9))
    .force('collision', forceCollide<PhysicsNode>(node => node.radius).iterations(1))
    .force('x', forceX<PhysicsNode>(node => dragging ? node.anchorX : 0).strength(forceWeights.center * (dragging ? 0.24 : 0.036)))
    .force('y', forceY<PhysicsNode>(node => dragging ? node.anchorY : 0).strength(forceWeights.center * (dragging ? 0.24 : 0.036)))
  remaining = dragging ? 0 : 96
}

self.onmessage = (event: MessageEvent<GraphMotionInput>): void => {
  const message = event.data
  if (message.type === 'layout' || message.type === 'drag') {
    clearTimeout(timer)
    timer = undefined
    revision = message.revision
    if (message.type === 'drag') start(message.data, message.id, message.fixed)
    else start(message.data)
  } else if (message.revision !== revision) return
  else if (simulation && pinned) {
    target = { x: message.x, y: message.y }
    if (message.type === 'release') {
      phase = 'release'
      simulation.alphaTarget(0)
      remaining = 28
    }
    return
  }
  if (timer === undefined) timer = setTimeout(frame, 0)
}
