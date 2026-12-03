import { onBeforeUnmount, reactive, watch } from 'vue'
import type { Ref } from 'vue'
import { getMessageExtractions, retryMessageExtraction } from '@/api/cognition'
import type { MessageExtractions } from '@/types/cognition'

/** Local lifecycle for one explicitly opened extraction popover. */
interface ExtractionPopoverState { data: MessageExtractions | null; loading: boolean; busy: boolean; error: string }
/** Fetch only while open and poll only pending/running jobs, ignoring obsolete responses. */
export function useMessageExtractions(messageId: () => string, visible: Ref<boolean>) {
  const state = reactive<ExtractionPopoverState>({ data: null, loading: false, busy: false, error: '' })
  let timer: ReturnType<typeof setTimeout> | undefined, generation = 0
  /** Read authoritative snapshots for this reply, preserving rendered results during polling. */
  async function load(): Promise<void> {
    if (!visible.value) return
    const revision = ++generation, identity = messageId()
    clearTimeout(timer)
    state.loading = !state.data; state.error = ''
    try {
      const data = await getMessageExtractions({ messageId: identity })
      if (revision !== generation || !visible.value || identity !== messageId()) return
      state.data = data
      if (data.items.some(item => ['pending', 'running'].includes(item.status))) timer = setTimeout(() => { void load() }, 1000)
    } catch (error) { if (revision === generation) state.error = String(error) }
    finally { if (revision === generation) state.loading = false }
  }
  /** Explicitly regenerate one domain without affecting the answer stream. */
  async function retry(mode: 'memory' | 'graph'): Promise<void> {
    if (state.busy) return
    const identity = messageId()
    state.busy = true; state.error = ''
    try { await retryMessageExtraction({ messageId: identity, mode }); if (identity === messageId()) await load() }
    catch (failure) { if (identity === messageId()) state.error = String(failure) }
    finally { state.busy = false }
  }
  watch(() => [visible.value, messageId()], () => {
    generation++; clearTimeout(timer); state.data = null; state.error = ''; state.loading = false
    if (visible.value) void load()
  })
  onBeforeUnmount(() => { generation++; clearTimeout(timer) })
  return { state, load, retry }
}
