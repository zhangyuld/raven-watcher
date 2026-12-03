import type { WindowAction, WindowState } from '@/types/desktop'
/** Apply one whitelisted desktop action. */
export function controlWindow(action: WindowAction): Promise<void> { return window.desktop.windowAction(action) }
/** Read native focus and maximized state. */
export function getWindowState(): Promise<WindowState> { return window.desktop.getWindowState() }
/** Observe native changes and dispose on component teardown. */
export function observeWindowState(callback: (state: WindowState) => void): () => void { return window.desktop.onWindowState(callback) }
/** Listen for native task notification clicks on the host desktop. */
export function observeTaskNotice(callback: (conversationId: string) => void): (() => void) | undefined {
  return window.desktop.onTaskNoticeOpen?.(callback)
}

/** Size methods exposed by the Windows Wails runtime to its own WebView. */
interface WailsWindowRuntime {
  WindowGetSize(): Promise<{ w: number; h: number }>
  WindowGetPosition(): Promise<{ x: number; y: number }>
  WindowIsNormal(): Promise<boolean>
  WindowSetSize(width: number, height: number): void
  WindowSetMinSize(width: number, height: number): void
  WindowSetPosition(x: number, y: number): void
}

/** Return the native runtime only inside the installed Wails shells. */
function windowSizingRuntime(): WailsWindowRuntime | undefined {
  if (!window.desktop?.wailsHost && window.ravenRemoteDesktop?.mode !== 'local') return undefined
  return (window as Window & { runtime?: WailsWindowRuntime }).runtime
}

/** Report whether the chat can resize its native window. */
export function canResizeDesktopWindow(): boolean {
  return Boolean(windowSizingRuntime()?.WindowGetSize)
}

const settingsMinimumWidth = 1220

/** Keep the settings layout visible even when chat supplies a smaller viewport floor. */
export function setDesktopMinimumWidth(viewportWidth = settingsMinimumWidth): void {
  const frame = Math.max(0, window.outerWidth - window.innerWidth)
  windowSizingRuntime()?.WindowSetMinSize(Math.ceil(Math.max(settingsMinimumWidth, viewportWidth) + frame), 530)
}

/** Original viewport width and horizontal position before expanding the chat window. */
export interface WindowWidthSnapshot {
  width: number
  left: number
  displayLeft: number
  displayTop: number
}

/** Expand or restore the viewport horizontally, clamping the outer window to the screen work area. */
export async function resizeDesktopWindowWidth(width: number, original?: WindowWidthSnapshot): Promise<WindowWidthSnapshot | undefined> {
  const runtime = windowSizingRuntime()
  if (!runtime || !await runtime.WindowIsNormal()) return
  const size = await runtime.WindowGetSize()
  const { availWidth, availLeft = 0, availTop = 0 } = window.screen as Screen & { availLeft?: number; availTop?: number }
  const snapshot = { width: window.innerWidth, left: window.screenX, displayLeft: availLeft, displayTop: availTop }
  const border = Math.max(0, size.w - snapshot.width)
  const target = Math.min(availWidth, Math.ceil(width) + border)
  const desiredLeft = original?.displayLeft === availLeft && original.displayTop === availTop ? original.left : snapshot.left
  const left = Math.max(availLeft, Math.min(desiredLeft, availLeft + availWidth - target))

  if (left !== snapshot.left) {
    // Wails takes physical offsets from the monitor work area on Windows.
    const scale = window.devicePixelRatio
    const position = await runtime.WindowGetPosition()
    const expectedX = position.x + Math.round((left - snapshot.left) * scale)
    runtime.WindowSetPosition(Math.round((left - availLeft) * scale), Math.round((window.screenY - availTop) * scale))
    // Wails dispatches moves and resizes asynchronously. Wait for the move before resizing.
    let moved = false
    for (let attempt = 0; attempt < 12; attempt++) {
      const current = await runtime.WindowGetPosition()
      if (Math.abs(current.x - expectedX) <= 2) {
        moved = true
        break
      }
      await new Promise<void>(resolve => setTimeout(resolve, 20))
    }
    if (!moved && target >= size.w) return
  }
  if (target !== size.w) runtime.WindowSetSize(target, size.h)
  return snapshot
}
