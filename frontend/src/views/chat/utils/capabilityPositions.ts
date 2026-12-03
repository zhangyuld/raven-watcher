import type { CapabilityReference, MessageCapability } from '@/types/chat'

/** Keep inline references anchored around the replaced range of a textarea edit. */
export function rebaseCapabilityPositions<T extends Pick<CapabilityReference, 'position'>>(before: string, after: string, references: T[]): T[] {
  if (before === after || !references.some(item => item.position != null)) return references
  let start = 0
  while (start < Math.min(before.length, after.length) && before[start] === after[start]) start++
  let oldEnd = before.length
  let newEnd = after.length
  while (oldEnd > start && newEnd > start && before[oldEnd - 1] === after[newEnd - 1]) { oldEnd--; newEnd-- }
  return references.map(item => {
    const position = item.position
    if (position == null || position <= start) return item
    return { ...item, position: position < oldEnd ? start : position + newEnd - oldEnd }
  })
}

/** Project only the user-selected tool and skill metadata carried by a message. */
export function messageCapabilities(references: CapabilityReference[]): MessageCapability[] {
  return references.flatMap(({ kind, id, name, position }) => kind === 'tool' || kind === 'skill' ? [{ kind, id, name, position }] : [])
}
