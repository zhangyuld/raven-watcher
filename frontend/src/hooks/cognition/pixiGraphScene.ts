import 'pixi.js/unsafe-eval'
import { Application, Color, Container, Graphics, Sprite, Text } from 'pixi.js'
import type { GraphCanvasNode, GraphView } from '@/types/cognition'
import type { CanvasSnapshot } from './useCanvasGraph'
import { GRAPH_NODE_SIZE } from './graphNodeMetrics'
import { canvasLinks, linkPath, segmentDistance, type CanvasLink } from './pixiGraphGeometry'
import type { GraphMotionInput, GraphMotionFrame, GraphPoint } from './pixiGraphTypes'

/** Canvas callbacks keep selection and lifecycle owned by the surrounding Vue component. */
interface SceneOptions {
  host: HTMLElement
  select: (id: string) => void
  allowWheel: () => boolean
  zoomChanged: (zoom: number) => void
  failed: (reason: unknown) => void
}
interface SceneNode extends GraphPoint { fact: GraphCanvasNode; label: string; sprite: Sprite }
interface SceneLink extends CanvasLink { path: GraphPoint[]; batch: number }
interface Gesture { id: string; start: GraphPoint; last: GraphPoint; moved: boolean }

/** Create an event-driven WebGL scene with persistent simulation and cached world coordinates. */
export async function createPixiGraph(options: SceneOptions) {
  const { host } = options
  const app = new Application()
  try {
    await app.init({ preference: ['webgl'], autoStart: false, width: Math.max(1, host.clientWidth),
      height: Math.max(1, host.clientHeight), backgroundAlpha: 0, antialias: true,
      autoDensity: true, resolution: Math.min(window.devicePixelRatio || 1, 2) })
  } catch (error) {
    if (app.renderer) app.destroy()
    throw error
  }
  const world = new Container(), lines = new Container(), markers = new Container(), textLayer = new Container()
  const emphasis = new Graphics()
  const prototype = new Graphics().circle(0, 0, GRAPH_NODE_SIZE / 2).fill(0xffffff)
  const texture = app.renderer.generateTexture({ target: prototype, resolution: 2 })
  prototype.destroy()
  world.addChild(lines, emphasis, markers, textLayer)
  app.stage.addChild(world)
  let worker: Worker
  try {
    worker = new Worker(new URL('./pixiGraphLayout.worker.ts', import.meta.url), { type: 'module' })
  } catch (error) {
    app.destroy({ removeView: true }, { children: true })
    texture.destroy(true)
    throw error
  }
  const canvas = app.canvas
  host.append(canvas)
  const events = new AbortController(), listener = { signal: events.signal }
  const coordinates = new Map<string, GraphPoint>()
  const nodes = new Map<string, SceneNode>(), links = new Map<string, SceneLink>()
  const adjacent = new Map<string, Set<SceneLink>>()
  const batches: { shape: Graphics; links: SceneLink[] }[] = []
  const dirty = new Set<number>(), labels = new Map<string, Text>()
  let value: GraphView = { entities: [], relations: [], truncated: false }
  let name = (node: GraphCanvasNode) => node.name
  let zoom = 0.6, revision = 0, frame = 0, selected = '', hovered = '', topology = ''
  let gesture: Gesture | undefined, settling = false, initialized = false, disposed = false
  let pendingMove: Extract<GraphMotionInput, { x: number }> | undefined
  let palette = { node: '#999999', text: '#303133', active: '#409eff' }
  let nodeTint = 0x999999, activeTint = 0x409eff

  /** Schedule at most one render per display frame. */
  function schedule(): void {
    if (!frame && !disposed) frame = requestAnimationFrame(() => {
      try { render() } catch (error) { options.failed(error) }
    })
  }

  /** Store a changed position and invalidate only its incident edge batches. */
  function place(id: string, point: GraphPoint): void {
    const node = nodes.get(id)
    if (!node) return
    node.x = point.x; node.y = point.y
    node.sprite.position.set(point.x, point.y)
    coordinates.set(id, { x: point.x, y: point.y })
    for (const link of adjacent.get(id) ?? []) dirty.add(link.batch)
  }

  /** Append a cached path to a batch without allocating a graphics object per edge. */
  function strokePath(shape: Graphics, path: GraphPoint[]): void {
    shape.moveTo(path[0].x, path[0].y)
    for (const point of path.slice(1)) shape.lineTo(point.x, point.y)
  }

  /** Reuse text textures and limit the number of visible labels at overview zoom levels. */
  function showLabel(key: string, content: string, point: GraphPoint, color: string, alpha = 1): void {
    let label = labels.get(key)
    if (!label) {
      label = new Text({ text: content, style: { fontFamily: 'Segoe UI, Microsoft YaHei, sans-serif', fontSize: 12, fill: color } })
      label.anchor.set(0.5, 0)
      labels.set(key, label)
      textLayer.addChild(label)
    }
    if (label.text !== content) label.text = content
    if (label.style.fill !== color) label.style.fill = color
    label.visible = true
    label.alpha = alpha
    label.position.set(point.x, point.y)
  }

  /** Paint changed edge batches and refresh visible labels against the current viewport. */
  function render(): void {
    frame = 0
    if (pendingMove) { worker.postMessage(pendingMove); pendingMove = undefined }
    for (const index of dirty) {
      const batch = batches[index]
      batch.shape.clear()
      for (const link of batch.links) {
        link.path = linkPath(link, nodes.get(link.edge.subject_id)!, nodes.get(link.edge.object_id)!)
        strokePath(batch.shape, link.path)
      }
      batch.shape.stroke({ color: palette.node, width: 1 / Math.max(zoom, 0.65), alpha: 0.52 })
    }
    dirty.clear()
    emphasis.clear()
    for (const label of labels.values()) label.visible = false
    const focus = gesture?.moved && nodes.has(gesture.id) ? gesture.id : nodes.has(hovered) ? hovered : ''
    const incident = adjacent.get(focus)
    const neighbors = new Set([focus])
    for (const { edge } of incident ?? []) {
      neighbors.add(edge.subject_id)
      neighbors.add(edge.object_id)
    }
    lines.alpha = focus ? 0.18 : 1
    const active = new Set((focus ? [focus] : [selected, hovered]).filter(Boolean))
    let remainingLabels = zoom >= 0.9 ? 220 : zoom >= 0.45 ? 65 : 0
    for (const [id, node] of nodes) {
      const highlighted = active.has(id)
      const nearby = !focus || neighbors.has(id)
      const tint = highlighted ? activeTint : nodeTint
      if (node.sprite.tint !== tint) node.sprite.tint = tint
      node.sprite.alpha = nearby ? 1 : 0.2
      const x = node.x * zoom + world.x, y = node.y * zoom + world.y
      const inViewport = x >= 0 && y >= 0 && x <= app.screen.width && y <= app.screen.height
      if (highlighted || (inViewport && ((focus && nearby) || remainingLabels > 0))) {
        showLabel(id, node.label, { x: node.x, y: node.y + 10 }, palette.text, nearby ? 1 : 0.2)
        if (!highlighted && !(focus && nearby)) remainingLabels--
      }
    }
    for (const id of active) {
      for (const neighbor of adjacent.get(id) ?? []) if (neighbor.path.length) strokePath(emphasis, neighbor.path)
      const link = links.get(id)
      if (!link?.path.length) continue
      strokePath(emphasis, link.path)
      const end = link.path.at(-1)!, previous = link.path.at(-2)!
      const angle = Math.atan2(end.y - previous.y, end.x - previous.x)
      const tip = { x: end.x - Math.cos(angle) * 8, y: end.y - Math.sin(angle) * 8 }
      for (const side of [-1, 1]) {
        emphasis.moveTo(tip.x, tip.y).lineTo(tip.x - Math.cos(angle + side * 0.48) * 12, tip.y - Math.sin(angle + side * 0.48) * 12)
      }
      const first = link.path[0], middle = link.path.length === 2 ? { x: (first.x + end.x) / 2, y: (first.y + end.y) / 2 } : link.path[Math.floor(link.path.length / 2)]
      showLabel(id, link.edge.predicate, middle, palette.active)
    }
    emphasis.stroke({ color: palette.active, width: 2 / zoom })
    app.render()
  }

  /** Apply only messages from the current graph or drag. */
  worker.onmessage = (event: MessageEvent<GraphMotionFrame>) => {
    if (event.data.revision !== revision || disposed) return
    for (const point of event.data.positions) place(point.id, point)
    settling = !event.data.done
    schedule()
  }
  worker.onerror = event => options.failed(event.message || '图谱布局计算失败')

  /** Restart force layout from the current coordinates. */
  function layout(): void {
    pendingMove = undefined
    settling = nodes.size > 0
    worker.postMessage({ type: 'layout', revision: ++revision, data: {
      nodes: [...nodes].map(([id, node]) => ({ id, name: node.label, x: node.x, y: node.y })),
      edges: [...links.values()].map(({ edge }) => ({ id: edge.id, source: edge.subject_id, target: edge.object_id })),
    } } satisfies GraphMotionInput)
  }

  /** Rebuild scene objects for a changed topology and seed the first frame from retained positions. */
  function replace(graph: GraphView, label: typeof name, reset = false): void {
    value = graph; name = label
    const next = JSON.stringify([graph.entities.map(node => node.id), graph.relations.map(edge => [edge.id, edge.subject_id, edge.object_id])])
    if (!reset && next === topology) {
      for (const fact of graph.entities) { const node = nodes.get(fact.id)!; node.fact = fact; node.label = label(fact) }
      for (const edge of graph.relations) {
        const link = links.get(edge.id)
        if (link) link.edge = edge
      }
      schedule()
      return
    }
    topology = next
    gesture = undefined; hovered = ''
    if (reset) coordinates.clear()
    if (coordinates.size > Math.max(12000, nodes.size * 3)) {
      for (const id of coordinates.keys()) if (!nodes.has(id)) coordinates.delete(id)
    }
    for (const node of nodes.values()) node.sprite.destroy()
    for (const batch of batches) batch.shape.destroy()
    for (const text of labels.values()) text.destroy()
    nodes.clear(); links.clear(); adjacent.clear(); labels.clear(); batches.length = 0; dirty.clear()
    const neighbor = new Map<string, GraphPoint>()
    for (const edge of graph.relations) {
      const a = coordinates.get(edge.subject_id), b = coordinates.get(edge.object_id)
      if (a) neighbor.set(edge.object_id, a)
      if (b) neighbor.set(edge.subject_id, b)
    }
    graph.entities.forEach((fact, index) => {
      const anchor = neighbor.get(fact.id) ?? { x: 0, y: 0 }
      const angle = index * 2.399963, distance = neighbor.has(fact.id) ? 55 : 43 * Math.sqrt(index)
      const point = coordinates.get(fact.id) ?? { x: anchor.x + Math.cos(angle) * distance, y: anchor.y + Math.sin(angle) * distance }
      const sprite = new Sprite(texture)
      sprite.anchor.set(0.5)
      markers.addChild(sprite)
      nodes.set(fact.id, { ...point, fact, label: label(fact), sprite })
      place(fact.id, point)
    })
    for (const link of canvasLinks(graph.relations)) {
      if (!nodes.has(link.edge.subject_id) || !nodes.has(link.edge.object_id)) continue
      const batch = Math.floor(links.size / 96)
      if (!batches[batch]) { const shape = new Graphics(); lines.addChild(shape); batches.push({ shape, links: [] }) }
      const drawable = { ...link, path: [], batch }
      batches[batch].links.push(drawable); links.set(link.edge.id, drawable); dirty.add(batch)
      for (const id of [link.edge.subject_id, link.edge.object_id]) {
        const incident = adjacent.get(id) ?? new Set<SceneLink>()
        incident.add(drawable); adjacent.set(id, incident)
      }
    }
    if (!initialized || reset) { initialized = true; world.position.set(app.screen.width / 2, app.screen.height / 2); setZoom(0.6) }
    layout()
    schedule()
  }

  /** Convert browser events into local viewport coordinates. */
  function pointer(event: MouseEvent): GraphPoint {
    const bounds = canvas.getBoundingClientRect()
    return { x: event.clientX - bounds.left, y: event.clientY - bounds.top }
  }
  /** Convert viewport coordinates into layout coordinates. */
  function toWorld(point: GraphPoint): GraphPoint { return { x: (point.x - world.x) / zoom, y: (point.y - world.y) / zoom } }

  /** Pick nodes first, then the closest rendered edge. */
  function hit(point: GraphPoint): string {
    const location = toWorld(point)
    let id = '', distance = Math.max(9, 10 / zoom)
    for (const [key, node] of nodes) {
      const d = Math.hypot(location.x - node.x, location.y - node.y)
      if (d < distance) { distance = d; id = key }
    }
    if (id) return id
    distance = 5 / zoom
    for (const [key, link] of links) for (let index = 1; index < link.path.length; index++) {
      const d = segmentDistance(location, link.path[index - 1], link.path[index])
      if (d < distance) { distance = d; id = key }
    }
    return id
  }

  /** Reuse the worker with nearby collision candidates and at most two hops of neighbors. */
  function beginDrag(id: string): void {
    const node = nodes.get(id)!
    const local = new Set([id])
    let frontier = [id]
    for (let depth = 0; depth < 2; depth++) {
      const next: string[] = []
      for (const key of frontier) for (const { edge } of adjacent.get(key) ?? []) {
        const neighbor = key === edge.subject_id ? edge.object_id : edge.subject_id
        if (!local.has(neighbor) && local.size < 96) { local.add(neighbor); next.push(neighbor) }
      }
      frontier = next
    }
    for (const [key, other] of nodes) if (local.size < 120 && Math.hypot(other.x - node.x, other.y - node.y) < 165) local.add(key)
    const fixed: string[] = []
    for (const [key, other] of nodes) {
      if (fixed.length >= 24) break
      if (!local.has(key) && Math.hypot(other.x - node.x, other.y - node.y) < 270) {
        local.add(key)
        fixed.push(key)
      }
    }
    worker.postMessage({ type: 'drag', revision: ++revision, id, fixed, data: {
      nodes: [...local].map(key => { const other = nodes.get(key)!; return { id: key, name: other.label, x: other.x, y: other.y } }),
      edges: [...links.values()].filter(({ edge }) => local.has(edge.subject_id) && local.has(edge.object_id))
        .map(({ edge }) => ({ id: edge.id, source: edge.subject_id, target: edge.object_id })),
    } } satisfies GraphMotionInput)
  }

  /** Keep the zoom anchor pinned in the viewport. */
  function setZoom(next: number, anchor = { x: app.screen.width / 2, y: app.screen.height / 2 }): void {
    const origin = toWorld(anchor)
    zoom = Math.max(0.05, Math.min(4, next))
    world.scale.set(zoom)
    world.position.set(anchor.x - origin.x * zoom, anchor.y - origin.y * zoom)
    for (let index = 0; index < batches.length; index++) dirty.add(index)
    options.zoomChanged(zoom); schedule()
  }
  canvas.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0) return
    const point = pointer(event)
    gesture = { id: hit(point), start: point, last: point, moved: false }
    canvas.setPointerCapture(event.pointerId)
  }, listener)
  canvas.addEventListener('pointermove', event => {
    if (!event.isPrimary) return
    const point = pointer(event)
    if (!gesture) {
      const id = hit(point)
      if (id !== hovered) { hovered = id; canvas.style.cursor = id ? 'pointer' : 'grab'; schedule() }
      return
    }
    if (!gesture.moved && Math.hypot(point.x - gesture.start.x, point.y - gesture.start.y) < 4) return
    const node = nodes.get(gesture.id)
    if (!gesture.moved && node) beginDrag(gesture.id)
    gesture.moved = true
    const dx = point.x - gesture.last.x, dy = point.y - gesture.last.y
    if (node) {
      const next = { x: node.x + dx / zoom, y: node.y + dy / zoom }
      place(gesture.id, next)
      pendingMove = { type: 'move', revision, ...next }
    } else { world.x += dx; world.y += dy }
    gesture.last = point
    schedule()
  }, listener)
  /** Release the dragged node at its last rendered position. */
  function finish(event: PointerEvent): void {
    if (!event.isPrimary || !gesture) return
    if (!gesture.moved && event.type === 'pointerup' && gesture.id) options.select(gesture.id)
    const node = nodes.get(gesture.id)
    if (gesture.moved && node) {
      pendingMove = { type: 'release', revision, x: node.x, y: node.y }
      settling = true
    }
    gesture = undefined
    hovered = event.type === 'pointerup' ? hit(pointer(event)) : ''
    schedule()
  }
  canvas.addEventListener('pointerup', finish, listener)
  canvas.addEventListener('pointercancel', finish, listener)
  canvas.addEventListener('pointerleave', () => { if (!gesture) { hovered = ''; schedule() } }, listener)
  canvas.addEventListener('wheel', event => {
    if (!options.allowWheel()) return
    event.preventDefault()
    setZoom(zoom * Math.exp(-event.deltaY * 0.0015), pointer(event))
  }, { ...listener, passive: false })
  canvas.addEventListener('webglcontextlost', () => options.failed('WebGL 上下文已丢失'), listener)
  const resize = new ResizeObserver(() => {
    if (!host.clientWidth || !host.clientHeight) return
    world.x += (host.clientWidth - app.screen.width) / 2; world.y += (host.clientHeight - app.screen.height) / 2
    app.renderer.resize(host.clientWidth, host.clientHeight); schedule()
  })
  resize.observe(host)
  /** Read the current CSS theme without rebuilding the layout or text content. */
  function theme(): void {
    const css = getComputedStyle(document.documentElement)
    palette = { node: css.getPropertyValue('--graph-stroke').trim() || '#999999',
      text: css.getPropertyValue('--text-primary').trim() || '#303133',
      active: css.getPropertyValue('--el-color-primary').trim() || '#409eff' }
    nodeTint = new Color(palette.node).toNumber()
    activeTint = new Color(palette.active).toNumber()
    for (let index = 0; index < batches.length; index++) dirty.add(index)
    schedule()
  }
  const themes = new MutationObserver(theme)
  themes.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'data-theme', 'style'] })
  theme()
  /** Zoom to fit the current graph bounds. */
  function fit(): void {
    if (!nodes.size) return
    const all = [...nodes.values()]
    const xs = all.map(node => node.x), ys = all.map(node => node.y)
    const left = Math.min(...xs), right = Math.max(...xs), top = Math.min(...ys), bottom = Math.max(...ys)
    setZoom(Math.min(1.4, app.screen.width / (right - left + 120), app.screen.height / (bottom - top + 120)))
    world.position.set(app.screen.width / 2 - (left + right) / 2 * zoom, app.screen.height / 2 - (top + bottom) / 2 * zoom)
    schedule()
  }
  /** Expose viewport coordinates for the existing canvas integration. */
  function snapshot(): CanvasSnapshot {
    const screen = (point: GraphPoint) => ({ x: point.x * zoom + world.x, y: point.y * zoom + world.y })
    return { zoom, settling, markerSize: GRAPH_NODE_SIZE,
      nodes: [...nodes.values()].map(node => ({ id: node.fact.id, name: node.fact.name, ...screen(node) })),
      edges: [...links.values()].filter(link => link.path.length).map(link => {
        const a = link.path[0], b = link.path.at(-1)!
        const middle = link.path.length === 2 ? { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 } : link.path[Math.floor(link.path.length / 2)]
        return { id: link.edge.id, ...screen(middle) }
      }) }
  }
  return {
    replace, fit, snapshot, scale: (delta: number) => setZoom(zoom + delta),
    select: (id: string) => { selected = id; schedule() },
    reset: () => replace(value, name, true),
    destroy: () => {
      disposed = true
      cancelAnimationFrame(frame); events.abort(); worker.terminate(); resize.disconnect(); themes.disconnect()
      app.destroy({ removeView: true }, { children: true }); texture.destroy(true)
    },
  }
}
