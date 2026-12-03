import { onMounted, onBeforeUnmount, reactive } from 'vue'
import { getWindowState, observeWindowState } from '@/api/desktop/window'
import type { WindowState } from '@/types/desktop'
/** Track the native shell independently of browser focus/visibility heuristics. */
export function useWindowState(): WindowState {
  const state = reactive<WindowState>({ focused: false, maximized: false })
  let dispose: (() => void) | undefined
  let revision = 0
  onMounted(async () => {
    dispose = observeWindowState(value => { revision++; Object.assign(state, value) })
    const ticket = revision
    try { const value = await getWindowState(); if (ticket === revision) Object.assign(state, value) }
    catch { state.focused = false }
  })
  onBeforeUnmount(() => { revision++; dispose?.() })
  return state
}
