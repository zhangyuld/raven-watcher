import { computed, ref, watch, type Ref } from 'vue'
import type { Message } from '@/types/chat'

/** Local turn selection remains independent of pagination and streaming output. */
export interface MessageSelection {
  turnIds: Ref<string[]>
  selecting: Readonly<Ref<boolean>>
  toggle: (message: Message) => void
  clear: () => void
}
/** Select by server-resolved user anchors, including replies outside the loaded page. */
export function useMessageSelection(historyKey: () => string): MessageSelection {
  const turnIds = ref<string[]>([])
  const selecting = computed(() => turnIds.value.length > 0)
  /** Toggle the entire user/reply group rather than a single visible message. */
  function toggle(message: Message): void {
    const id = message.turn_user_id || (message.role === 'user' ? message.id : '')
    if (!id) return
    turnIds.value = turnIds.value.includes(id) ? turnIds.value.filter(item => item !== id) : [...turnIds.value, id]
  }
  /** Clear selection after a successful deletion or conversation change. */
  function clear(): void { turnIds.value = [] }
  watch(historyKey, clear)
  return { turnIds, selecting, toggle, clear }
}
