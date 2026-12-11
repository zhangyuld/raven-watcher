import type { GraphCanvasEdge } from '@/types/cognition'
import type { GraphPoint } from './pixiGraphTypes'

/** A drawable edge keeps parallel links and self-loops separately selectable. */
export interface CanvasLink { edge: GraphCanvasEdge; bend: number }

/** Assign stable offsets from the ordered relationship list. */
export function canvasLinks(edges: GraphCanvasEdge[]): CanvasLink[] {
  const groups = new Map<string, GraphCanvasEdge[]>()
  for (const edge of edges) {
    const key = JSON.stringify([edge.subject_id, edge.object_id].sort())
    const group = groups.get(key) ?? []
    group.push(edge)
    groups.set(key, group)
  }
  return Array.from(groups.values()).flatMap(group => group.map((edge, index) => ({
    edge,
    bend: edge.subject_id === edge.object_id ? index * 12 : (index - (group.length - 1) / 2) * 25 * (edge.subject_id < edge.object_id ? 1 : -1),
  })))
}

/** Sample the same path for both drawing and pointer hit testing. */
export function linkPath(link: CanvasLink, a: GraphPoint, b: GraphPoint): GraphPoint[] {
  if (link.edge.subject_id === link.edge.object_id) {
    const radius = 18 + link.bend
    return Array.from({ length: 17 }, (_, index) => {
      const angle = Math.PI / 2 + index * Math.PI / 8
      return { x: a.x + Math.cos(angle) * radius, y: a.y - radius + Math.sin(angle) * radius }
    })
  }
  const length = Math.hypot(b.x - a.x, b.y - a.y)
  if (!link.bend || !length) return [a, b]
  const control = { x: (a.x + b.x) / 2 - (b.y - a.y) * link.bend / length, y: (a.y + b.y) / 2 + (b.x - a.x) * link.bend / length }
  return Array.from({ length: 9 }, (_, index) => {
    const t = index / 8, s = 1 - t
    return { x: s * s * a.x + 2 * s * t * control.x + t * t * b.x, y: s * s * a.y + 2 * s * t * control.y + t * t * b.y }
  })
}

/** Measure distance to an edge segment in world coordinates. */
export function segmentDistance(point: GraphPoint, a: GraphPoint, b: GraphPoint): number {
  const dx = b.x - a.x, dy = b.y - a.y
  const t = Math.max(0, Math.min(1, ((point.x - a.x) * dx + (point.y - a.y) * dy) / (dx * dx + dy * dy || 1)))
  return Math.hypot(point.x - a.x - dx * t, point.y - a.y - dy * t)
}
