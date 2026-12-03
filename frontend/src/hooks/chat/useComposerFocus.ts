import { nextTick, watch } from 'vue'
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'

/** Composer lifecycle inputs; the chat module remains the source of conversation and run state. */
interface ComposerFocusOptions {
  conversationId: () => string
  busy: () => boolean
  disabled: () => boolean
  input: () => HTMLElement | undefined
}
/** Focus after navigation or a terminal reply, waiting for readiness without interrupting overlays. */
export function useComposerFocus(options: ComposerFocusOptions): void {
  const mobile = useMobileLayout()
  let pending = true
  watch(
    () => [options.conversationId(), options.busy(), options.disabled(), options.input()] as const,
    async ([conversationId, busy, disabled, input], previous, onCleanup) => {
      let stale = false
      onCleanup(() => { stale = true })
      if (!previous || conversationId !== previous[0] || previous[1] && !busy) pending = true
      if (mobile.value || !pending || busy || disabled || !input) return
      await nextTick()
      if (mobile.value || stale || !input.isConnected || options.disabled()) return
      pending = false
      const overlayOpen = Array.from(document.querySelectorAll<HTMLElement>('[role="dialog"], [role="menu"], [role="listbox"], .el-popper')).some(element => element.getClientRects().length > 0 && getComputedStyle(element).visibility !== 'hidden')
      if (!overlayOpen) input.focus({ preventScroll: true })
    },
    { immediate: true, flush: 'post' }
  )
}
