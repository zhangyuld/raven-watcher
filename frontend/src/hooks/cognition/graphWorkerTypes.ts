/** Serializable layout input; source text and model credentials never enter the worker. */
export interface GraphLayoutInput { nodes: { id: string; name?: string; x?: number; y?: number }[]; edges: { id: string; source: string; target: string }[] }
/** World coordinates returned by the local AntV layout worker. */
export interface GraphLayoutOutput { positions?: Record<string, { x: number; y: number }>; error?: string }
/** Worker-owned local spring simulation; the dragged node stays pinned at the pointer. */
export type GraphDragInput = { type: 'start'; data: GraphLayoutInput; id: string } | { type: 'move' | 'release'; x: number; y: number }
/** Each bounded frame includes only movable neighbors, never the dragged node. */
export interface GraphDragOutput extends GraphLayoutOutput { done: boolean }
