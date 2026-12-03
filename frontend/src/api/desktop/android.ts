import { androidWebView } from './browser'

/** Native menu commands are available only in APKs advertising the shell navigation contract. */
export const androidShell = androidWebView && /\bRavenShell\/1(?:\s|$)/.test(navigator.userAgent)
export const androidFileOpen = androidShell && /\bRavenOpenFile\/1(?:\s|$)/.test(navigator.userAgent)
/** The Android shell resolves these identities to its fixed authenticated document routes. */
interface AndroidDocument { source: 'attachment' | 'artifact'; id: string; name: string }
/** Request the system chooser from a direct gesture without exposing a native bridge to script. */
export function openAndroidDocument({ source, id, name }: AndroidDocument): void {
  if (!androidFileOpen) return
  const url = new URL('/__raven_shell__/open-file', window.location.origin)
  url.search = new URLSearchParams({ source, id, name }).toString()
  window.location.assign(url.href)
}
/** Trigger a native screen through a same-origin, user-initiated navigation intercepted by WebView. */
export function openAndroidAction(action: 'address' | 'reload' | 'about'): void {
  if (androidShell) window.location.assign(new URL(`/__raven_shell__/${action}`, window.location.origin).href)
}
