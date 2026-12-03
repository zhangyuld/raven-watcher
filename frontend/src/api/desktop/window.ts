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
