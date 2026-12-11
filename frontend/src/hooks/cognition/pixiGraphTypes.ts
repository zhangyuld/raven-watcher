import type { GraphLayoutInput } from './graphWorkerTypes'

/** World position shared by the renderer and its force worker. */
export interface GraphPoint { x: number; y: number }
/** Commands carry a revision so obsolete results cannot move a newer graph. */
export type GraphMotionInput =
  | { type: 'layout'; revision: number; data: GraphLayoutInput }
  | { type: 'drag'; revision: number; id: string; fixed: string[]; data: GraphLayoutInput }
  | { type: 'move' | 'release'; revision: number; x: number; y: number }
/** Incremental world positions from one simulation batch. */
export interface GraphMotionFrame { revision: number; positions: (GraphPoint & { id: string })[]; done: boolean }
