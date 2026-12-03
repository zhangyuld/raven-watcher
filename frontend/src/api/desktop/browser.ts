/** Browser session and safe adapters for the existing desktop-facing business API. */
import { reactive } from 'vue'
import type { DesktopBridge, DesktopRuntime } from '@/types/desktop'

/** Runtime mode is independent from viewport size and cannot be changed by resizing. */
export const webClient = !window.desktop
/** A native shell may expose local pet controls while authentication stays remote. */
export const remoteDesktop = webClient && Boolean(window.ravenRemoteDesktop)
/** A bundled desktop renderer still authenticates through the remote gateway. */
const localRemoteDesktop = remoteDesktop && window.ravenRemoteDesktop?.mode === 'local'
/** Display-only shell detection; authentication and gateway permissions never depend on this marker. */
export const androidWebView = webClient && /\bRavenWatcherAndroid\//.test(navigator.userAgent)
/** APK-local preference from its address dialog; old APKs and ordinary browsers keep long polling. */
export const browserStreamMode: 'sse' | 'poll' = androidWebView && /\bRavenTransport\/sse(?:\s|$)/.test(navigator.userAgent) ? 'sse' : 'poll'
/** Browser authentication state; credentials stay in an HttpOnly cookie. */
export const browserSession = reactive<{ ready: boolean; authenticated: boolean; runtime: DesktopRuntime | null; error: string }>({ ready: !webClient, authenticated: !webClient, runtime: null, error: '' })
/** Saved settings version used to reject stale browser edits. */
let settingsRevision = ''
/** Preserve the last version obtained from the corresponding editor response. */
const revisions: Record<string, string> = {}
/** Resolve the settings edit domain for conflict validation. */
export function editDomain(path: string): string { return path.startsWith('/personas') ? 'personas' : path.startsWith('/connections') ? 'models' : path.startsWith('/web') ? 'web' : path === '/settings/theme' ? 'theme' : 'general' }
/** Remember saved versions without advancing other mounted editors. */
export function recordRevision(response: Response, domain?: string): void {
  const all = response.headers.get('X-Raven-Revisions')
  if (all) { Object.assign(revisions, JSON.parse(all) as Record<string, string>); return }
  const value = response.headers.get('X-Raven-Revision')
  if (!value) return
  if (!domain) { settingsRevision = value; for (const key of ['general', 'theme', 'personas', 'models', 'web']) revisions[key] = value }
  else revisions[domain] = value
}
/** Return the editor baseline for authenticated settings writes. */
export function browserRevision(domain: string): string { return revisions[domain] ?? settingsRevision }
/** Expire the rendered workspace after the server rejects a session. */
export function expireBrowserSession(): void { browserSession.authenticated = false; browserSession.runtime = null }
/** Gateway error with the status used to distinguish signed-out and disconnected states. */
class BrowserRequestError extends Error {
  constructor(message: string, readonly status: number) { super(message) }
}
/** Fetch same-origin gateway endpoints without exposing the private backend token. */
export async function browserRequest<T>(path: string, body?: unknown, domain?: string): Promise<T> {
  const response = await fetch(path, { method: body === undefined ? 'GET' : 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-Raven-CSRF': browserSession.runtime?.csrf ?? '', 'X-Raven-Revision': browserRevision(domain ?? 'general') }, body: body === undefined ? undefined : JSON.stringify(body) })
  if (!response.ok) { if (response.status === 401) expireBrowserSession(); const error = await response.json().catch(() => ({})); throw new BrowserRequestError(error.detail || '请求失败，请重试', response.status) }
  if (domain) recordRevision(response, domain)
  return response.json() as Promise<T>
}
/** Restore a cookie-backed session when opening or reloading the browser. */
export async function restoreBrowserSession(): Promise<void> {
  try { browserSession.runtime = await browserRequest<DesktopRuntime>('/remote/session'); browserSession.authenticated = true; browserSession.error = '' }
  catch (error) {
    browserSession.error = String(error)
    if (localRemoteDesktop && !(error instanceof BrowserRequestError && error.status === 401)) throw error
  }
  finally { browserSession.ready = true }
}
/** Login uses the dedicated access password, never an upstream model key. */
export async function loginBrowser(password: string): Promise<void> { await browserRequest('/remote/login', { password }); await restoreBrowserSession() }
/** Clear the server session and close the browser workspace. */
export async function logoutBrowser(): Promise<void> { await browserRequest('/remote/logout', {}); expireBrowserSession() }
/** RPC input copied by the business adapter before entering the gateway. */
interface RpcParams { command: string; params: unknown; domain?: string }
/** Invoke one gateway-owned capability, without generic filesystem or native access. */
async function rpc<T>({ command, params, domain }: RpcParams): Promise<T> { return browserRequest<T>('/remote/rpc', { command, params }, domain) }
/** Install browser implementations before business components mount. */
export function installBrowserBridge(): void {
  if (!webClient) return
  const unsupported = async (): Promise<never> => { throw new Error('此功能仅支持桌面端') }
  const bridge: DesktopBridge = {
    accountState: unsupported, accountLogin: unsupported, accountLogout: unsupported, accountList: unsupported, accountCreate: unsupported, accountUpdate: unsupported,
    exportSiteBackup: unsupported, previewSiteBackup: unsupported, importSiteBackup: unsupported, cancelSiteBackup: unsupported,
    openRollbackBackups: unsupported, cleanRollbackBackups: unsupported,
    accountDelete: unsupported, accountModeration: unsupported,
    accountRename: unsupported,
    remoteStatus: unsupported, configureRemote: unsupported,
    petStatus: window.ravenRemoteDesktop?.petStatus ?? unsupported,
    petAct: window.ravenRemoteDesktop?.petAct ?? unsupported,
    getRuntime: async () => { if (!browserSession.runtime) throw new Error('请先登录'); return browserSession.runtime },
    saveConnection: params => rpc({ command: 'saveConnection', params, domain: 'models' }),
    testConnection: params => rpc({ command: 'testConnection', params }),
    listModels: params => rpc({ command: 'listModels', params }),
    credentialStatus: connectionId => rpc({ command: 'credentialStatus', params: { connectionId } }),
    hasApiKey: async connectionId => (await rpc<{ has_key: boolean }>({ command: 'credentialStatus', params: { connectionId } })).has_key,
    saveWebSettings: params => rpc({ command: 'saveWebSettings', params, domain: 'web' }),
    testWebSettings: params => rpc({ command: 'testWebSettings', params }),
    copyText: text => navigator.clipboard.writeText(text),
    openSource: async url => { const target = new URL(url); if (!['http:', 'https:'].includes(target.protocol)) throw new Error('链接不支持'); window.open(target.href, '_blank', 'noopener,noreferrer') },
    importClipboardFiles: async () => [], openDataFolder: unsupported, openKnowledgeFolder: unsupported, chooseWorkspace: unsupported,
    clientDownloads: { read: unsupported, choose: unsupported, save: unsupported, change: unsupported, saveOrigin: unsupported },
    openOriginalDocument: window.ravenRemoteDesktop?.openOriginalDocument,
    onTaskNoticeOpen: window.ravenRemoteDesktop?.onTaskNoticeOpen,
    windowAction: window.ravenRemoteDesktop?.windowAction ?? unsupported,
    getWindowState: window.ravenRemoteDesktop?.getWindowState ?? (async () => ({ focused: document.visibilityState === 'visible', maximized: false })),
    onWindowState: window.ravenRemoteDesktop?.onWindowState ?? (callback => { const change = (): void => callback({ focused: document.visibilityState === 'visible', maximized: false }); document.addEventListener('visibilitychange', change); return () => document.removeEventListener('visibilitychange', change) }),
  }
  window.desktop = bridge
}
