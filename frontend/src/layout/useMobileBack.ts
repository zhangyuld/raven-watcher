import { onActivated, onDeactivated, onMounted, onBeforeUnmount, type Ref } from 'vue'
import { useRouter } from 'vue-router'

/** Register a local temporary panel; returning true consumes only the current Back request. */
export function useMobileBackLayer(dismiss: () => boolean): void {
  /** Let only the first active temporary panel consume the request. */
  function handle(event: Event): void { if (!event.defaultPrevented && dismiss()) event.preventDefault() }
  /** Cached pages receive Back only while they are visible. */
  function attach(): void { window.addEventListener('raven:back-layer', handle) }
  /** Detach without changing the page's saved input or scroll position. */
  function detach(): void { window.removeEventListener('raven:back-layer', handle) }
  onMounted(attach); onActivated(attach); onDeactivated(detach); onBeforeUnmount(detach)
}

/** Identify visible teleported Element Plus panels, including those nested above a drawer. */
function topPanel(): HTMLElement | undefined {
  return Array.from(document.querySelectorAll<HTMLElement>('.el-overlay, .el-popper, .conversation-context-menu'))
    .filter(node => node.getClientRects().length > 0 && getComputedStyle(node).visibility !== 'hidden' && getComputedStyle(node).display !== 'none' && node.getAttribute('aria-hidden') !== 'true')
    .filter(node => !Array.from(node.classList).some(name => /-leave-(active|to|from)$/.test(name)))
    .sort((a, b) => (Number(getComputedStyle(b).zIndex) || 0) - (Number(getComputedStyle(a).zIndex) || 0))[0]
}

/** Coordinate native Back with transient panels and logical mobile destinations. */
export function useMobileBack(mobile: Ref<boolean>, drawer: Ref<boolean>): void {
  const router = useRouter()
  let navigating = false
  /** Dismiss one layer before leaving settings; the chat root is handled by the native shell. */
  function back(event: Event): void {
    if (!mobile.value) return
    const panel = topPanel()
    if (panel) {
      event.preventDefault()
      if (panel.matches('.conversation-context-menu')) {
        window.dispatchEvent(new Event('raven:back-layer', { cancelable: true }))
      } else if (panel.matches('.el-popper')) {
        const identities = [panel.id, ...Array.from(panel.querySelectorAll('[id]'), node => node.id)].filter(Boolean)
        const trigger = identities.flatMap(id => Array.from(document.querySelectorAll<HTMLElement>(`[aria-controls="${CSS.escape(id)}"], [aria-describedby="${CSS.escape(id)}"]`))).find(node => !panel.contains(node))
        if (trigger) { (trigger.closest<HTMLElement>('.el-select__wrapper') ?? trigger).click(); return }
        panel.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }))
        document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
        document.body.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }))
      } else {
        const close = panel.querySelector<HTMLButtonElement>('.el-message-box__headerbtn, .el-dialog__headerbtn, .el-drawer__close-btn')
        if (close && !close.disabled) close.click()
        else document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }))
      }
      return
    }
    if (navigating) { event.preventDefault(); return }
    if (!window.dispatchEvent(new Event('raven:back-layer', { cancelable: true }))) { event.preventDefault(); return }
    if (drawer.value) { event.preventDefault(); drawer.value = false; return }
    if (router.currentRoute.value.name !== 'chat') {
      event.preventDefault(); navigating = true
      void router.replace('/').finally(() => { navigating = false })
    }
  }
  onMounted(() => window.addEventListener('raven:back', back))
  onBeforeUnmount(() => window.removeEventListener('raven:back', back))
}
