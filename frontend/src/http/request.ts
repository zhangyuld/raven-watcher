import { getRuntime } from '@/api/desktop/runtime'
import type { DesktopRuntime } from '@/types/desktop'
import { webClient, remoteDesktop, browserSession, recordRevision, browserRevision, editDomain, expireBrowserSession } from '@/api/desktop/browser'

/** Obtain the authenticated local backend headers. */
export async function getTransport(): Promise<{ baseUrl: string; headers: Record<string, string> }> {
  const runtime: DesktopRuntime = await getRuntime()
  return { baseUrl: runtime.baseUrl, headers: { ...(runtime.token ? { Authorization: `Bearer ${runtime.token}` } : {}), ...(webClient ? { 'X-Raven-CSRF': browserSession.runtime?.csrf ?? '' } : {}), ...(remoteDesktop ? { 'X-Raven-Client': 'remote-desktop' } : {}), 'Content-Type': 'application/json' } }
}

/** Decode a safe backend error without including request headers or credentials. */
export async function responseError(response: Response): Promise<Error> {
  const body: { detail?: unknown } = await response.json().catch(() => ({}))
  return new Error(typeof body.detail === 'string' ? body.detail : `请求失败（${response.status}）`)
}

/** Local request options accepted by the fixed application API clients. */
interface RequestOptions { method?: 'GET' | 'POST' | 'PUT' | 'DELETE'; body?: unknown; signal?: AbortSignal; acceptRevision?: () => boolean }
/** Send an authenticated request to a local application module. */
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const transport = await getTransport()
  const timeout = AbortSignal.timeout(180000)
  const response = await fetch(transport.baseUrl + path, {
    method: options.method ?? 'GET', headers: { ...transport.headers, ...(webClient ? { 'X-Raven-Revision': browserRevision(editDomain(path)) } : {}) },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    signal: options.signal ? AbortSignal.any([options.signal, timeout]) : timeout,
  })
  if (!response.ok) { if (webClient && response.status === 401) expireBrowserSession(); throw await responseError(response) }
  const value = await response.json() as T
  if (webClient && (options.acceptRevision?.() ?? true)) recordRevision(response, path === '/settings' && (!options.method || options.method === 'GET') ? undefined : editDomain(path))
  return value
}
