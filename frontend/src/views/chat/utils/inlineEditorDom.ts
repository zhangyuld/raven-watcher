import type { CapabilityReference } from '@/types/chat'

/** References displayed as atomic tokens inside editable text. */
export function isInlineCapability(reference: CapabilityReference): boolean {
  return reference.kind === 'tool' || reference.kind === 'skill'
}

/** Match the rendered token to its authoritative draft reference. */
export function inlineCapabilityKey(reference: CapabilityReference): string {
  return `${reference.kind}:${reference.id}`
}

/** Decode contenteditable nodes into plain text and token positions. */
export function readInlineEditor(root: ParentNode, references: CapabilityReference[]): { text: string; references: CapabilityReference[] } {
  let text = ''
  const selected = new Map<string, CapabilityReference>()
  const lookup = new Map(references.filter(isInlineCapability).map(item => [inlineCapabilityKey(item), item]))
  function read(parent: ParentNode): void {
    for (const node of parent.childNodes) {
      if (node.nodeType === Node.TEXT_NODE) { text += node.textContent ?? ''; continue }
      if (!(node instanceof HTMLElement)) continue
      const key = node.dataset.capability
      if (key) {
        const item = lookup.get(key)
        if (item && !selected.has(key)) selected.set(key, { ...item, position: text.length })
      } else if (node.tagName === 'BR') {
        if (parent.childNodes.length > 1 && node.nextSibling) text += '\n'
      } else {
        if (node.tagName === 'DIV' && node.previousSibling) text += '\n'
        read(node)
      }
    }
  }
  read(root)
  return { text, references: references.flatMap(item => {
    if (!isInlineCapability(item)) return [item]
    const token = selected.get(inlineCapabilityKey(item))
    return token ? [token] : []
  }) }
}
