import type { DesktopRuntime } from '@/types/desktop'

/** Obtain the current desktop process's private backend connection. */
export async function getRuntime(): Promise<DesktopRuntime> {
  try { return await window.desktop.getRuntime() }
  catch (error) {
    if (String(error).includes('请先登录')) window.dispatchEvent(new Event('raven:account-expired'))
    throw error
  }
}
/** Read the actual application version instead of maintaining a UI copy. */
export async function getApplicationVersion(): Promise<string> { return (await getRuntime()).version }
