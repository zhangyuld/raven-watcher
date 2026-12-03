import { nextTick, reactive, ref } from 'vue'
import type { Ref } from 'vue'
import type { CapabilityReference } from '@/types/chat'

/** Composer-owned dollar query range and candidate menu lifecycle. */
interface MentionState { open: boolean; start: number; end: number; query: string }
/** Cursor operations shared by the native and inline editor surfaces. */
interface CapabilityInputSelection { selectionStart: () => number; focus: () => void; setSelectionRange: (position: number) => void }
/** Integrate dollar references while preserving unselected literal text and cursor position. */
export function useCapabilityMentions(draft: Ref<string>, getInput: () => CapabilityInputSelection | undefined, selected: Ref<CapabilityReference[]> = ref<CapabilityReference[]>([])) {
  const mention = reactive<MentionState>({ open: false, start: 0, end: 0, query: '' })
  /** Inspect only the text before the caret; ordinary dollar text remains unchanged. */
  function inspect(): void {
    const caret = getInput()?.selectionStart() ?? draft.value.length
    const match = draft.value.slice(0, caret).match(/(^|\s)\$([^\s$]*)$/u)
    mention.open = !!match
    if (match) { mention.start = caret - match[2]!.length - 1; mention.end = caret; mention.query = match[2]! }
  }
  /** Add a reference from either entry point without changing message text. */
  function add(reference: CapabilityReference): void {
    if (reference.kind === 'cognition') selected.value = selected.value.filter(item => item.kind !== 'cognition' || item.id.replace('no-', '') !== reference.id.replace('no-', ''))
    if (reference.kind === 'knowledge') selected.value = selected.value.filter(item => item.kind !== 'knowledge' || (reference.id !== '__none__' && item.id !== '__none__'))
    const exists = selected.value.some(item => item.kind === reference.kind && item.id === reference.id)
    if (!exists) selected.value = [...selected.value, reference]
    else if (reference.position != null) selected.value = selected.value.map(item =>
      item.kind === reference.kind && item.id === reference.id ? { ...item, position: reference.position } : item)
  }
  /** Consume only the explicitly selected dollar query and restore its cursor. */
  async function select(reference: CapabilityReference): Promise<void> {
    const caret = mention.start
    draft.value = draft.value.slice(0, mention.start) + draft.value.slice(mention.end)
    add({ ...reference, position: caret })
    mention.open = false
    await nextTick()
    const input = getInput()
    input?.focus(); input?.setSelectionRange(caret)
  }
  /** Remove one pending capability reference without touching message text. */
  function remove(reference: CapabilityReference): void { selected.value = selected.value.filter(item => item.kind !== reference.kind || item.id !== reference.id) }
  /** Reset accepted turn references together with the cleared message draft. */
  function clear(): void { selected.value = []; mention.open = false }
  return { selected, mention, inspect, select, add, remove, clear }
}
