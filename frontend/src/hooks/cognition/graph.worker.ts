import { canvasLayout } from './canvasLayout'
import type { GraphLayoutInput, GraphLayoutOutput } from './graphWorkerTypes'

/** Run the official AntV algorithm away from the renderer; termination cancels obsolete work. */
self.onmessage = async (event: MessageEvent<GraphLayoutInput>): Promise<void> => {
  try {
    const positions = await canvasLayout(event.data)
    self.postMessage({ positions } satisfies GraphLayoutOutput)
  } catch (error) { self.postMessage({ error: String(error) } satisfies GraphLayoutOutput) }
}
