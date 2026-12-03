/** Visible marker remains small while the external label participates in collision spacing. */
export const GRAPH_NODE_SIZE = 14
/** Shared font keeps worker measurements consistent with the rendered label. */
export const GRAPH_NODE_FONT = '"Segoe UI", "Microsoft YaHei", sans-serif'
const context = typeof OffscreenCanvas === 'undefined' ? null : new OffscreenCanvas(1, 1).getContext('2d')
/** Measure the single-line Canvas label envelope, including a readable gap. */
export function graphNodeRadius(name = ''): number {
  if (context) context.font = `12px ${GRAPH_NODE_FONT}`
  const width = Math.min(160, context?.measureText(name).width ?? Array.from(name).reduce((sum, char) => sum + (/[^\x00-\xff]/.test(char) ? 12 : /[MW]/.test(char) ? 11 : 7), 0))
  return Math.hypot(Math.max(14, width / 2) + 8, 30) + 8
}
