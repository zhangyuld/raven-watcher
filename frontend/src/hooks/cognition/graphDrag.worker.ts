import { createDragLayout } from './dragLayout'
import type { GraphDragInput, GraphDragOutput } from './graphWorkerTypes'

let simulation: ReturnType<typeof createDragLayout> | undefined
let timer: ReturnType<typeof setTimeout> | undefined
let released = false, ticks = 0
/** Publish bounded spring frames, then stop instead of leaving the worker calculating forever. */
function frame(): void {
  timer = undefined
  if (!simulation) return
  try {
    ticks += 4
    const done = released && ticks >= 80
    const positions = done ? simulation.settle() : simulation.step(4)
    self.postMessage({ positions, done } satisfies GraphDragOutput)
    if (done) { simulation.destroy(); simulation = undefined }
    else if (released || ticks < 48) timer = setTimeout(frame, 32)
  } catch (error) { simulation?.destroy(); simulation = undefined; self.postMessage({ error: String(error), done: true } satisfies GraphDragOutput) }
}
/** Coalesce pointer updates while keeping one worker-owned simulation for the gesture. */
self.onmessage = (event: MessageEvent<GraphDragInput>): void => {
  try {
    const input = event.data
    if (input.type === 'start') { clearTimeout(timer); simulation?.destroy(); simulation = createDragLayout(input.data, input.id); released = false; ticks = 0 }
    else { simulation?.move(input.x, input.y); released = input.type === 'release'; ticks = 0 }
    if (!timer) timer = setTimeout(frame, 0)
  } catch (error) { clearTimeout(timer); simulation?.destroy(); simulation = undefined; self.postMessage({ error: String(error), done: true } satisfies GraphDragOutput) }
}
