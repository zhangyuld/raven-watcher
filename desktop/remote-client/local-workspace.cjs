const path = require('node:path')
const { pathToFileURL } = require('node:url')

const scheme = 'raven-remote'
const localUrl = `${scheme}://workspace/`
const apiVersion = 1
const upstreamHeaders = ['accept', 'content-type', 'range', 'x-raven-csrf', 'x-raven-revision']

/** Match the bundled application without treating custom schemes as opaque origins. @param {URL} url */
function isLocalWorkspace(url) {
  return url.protocol === `${scheme}:` && url.host === 'workspace' && !url.username && !url.password
}

/** Report a connection or compatibility error through the existing gateway error contract. */
function gatewayError(status, detail) {
  return Response.json({ detail }, { status, headers: { 'Cache-Control': 'no-store' } })
}

/** Check the public gateway handshake before sending any account requests. */
async function probeGateway(origin, mode, request = fetch) {
  let response
  try {
    response = await request(origin + '/remote/health', { redirect: 'error', signal: AbortSignal.timeout(8000) })
  } catch {
    throw new Error('无法连接渡鸦主机，请检查服务地址和主机状态')
  }
  if (response.status >= 500) throw new Error('无法连接渡鸦主机，请检查服务地址和主机状态')
  const health = response.ok ? await response.json().catch(() => null) : null
  if (health?.service !== 'raven-watcher') throw new Error('此地址未提供渡鸦远程服务')
  if (mode === 'local' && health.desktopApi !== apiVersion) {
    throw new Error('主机与本地界面版本不兼容，请升级主机或在服务地址中选择网页兼容模式')
  }
}

/** Serve bundled UI and forward only its same-origin API paths to the selected HTTPS gateway. */
function createWorkspaceHandler({ root, fileFetch, sessionFetch, connection }) {
  /** @param {Request} request @returns {Promise<Response>} */
  return async function handleWorkspace(request) {
    const url = new URL(request.url)
    if (!isLocalWorkspace(url)) return gatewayError(404, '页面不存在')
    const { pathname } = url
    if (/^\/(api|remote)\//.test(pathname)) {
      const current = connection()
      if (!current) return gatewayError(503, '请先配置服务地址')
      try {
        await current.ensureCompatible()
        if (connection() !== current) return gatewayError(409, '服务地址已更换，请重试')
        const headers = new Headers({ 'X-Raven-Client': 'remote-desktop' })
        for (const name of upstreamHeaders) {
          const value = request.headers.get(name)
          if (value !== null) headers.set(name, value)
        }
        // Cookie storage belongs to the selected HTTPS origin in Electron's existing partition.
        const upstream = await sessionFetch(current.origin + pathname + url.search, {
          method: request.method, headers, credentials: 'include', redirect: 'error',
          signal: request.signal, ...(request.body ? { body: request.body, duplex: 'half' } : {}),
        })
        const returnedHeaders = new Headers(upstream.headers)
        for (const name of ['set-cookie', 'content-length', 'content-encoding', 'transfer-encoding']) returnedHeaders.delete(name)
        return new Response(upstream.body, { status: upstream.status, headers: returnedHeaders })
      } catch (error) {
        return gatewayError(503, error.message.startsWith('主机与本地界面') || error.message === '此地址未提供渡鸦远程服务'
          ? error.message : '无法连接渡鸦主机，请重连后重试')
      }
    }
    if (request.method !== 'GET' && request.method !== 'HEAD') return gatewayError(405, '请求方法不支持')
    const relative = pathname === '/' ? 'index.html' : pathname.slice(1)
    if (!/^(index\.html|assets\/[a-zA-Z0-9_./@-]+)$/.test(relative) ||
        relative.split('/').some(segment => !segment || segment.startsWith('.'))) return gatewayError(404, '页面不存在')
    // URL conversion and validation both precede the disk read.
    return fileFetch(pathToFileURL(path.join(root, relative)).href, { method: request.method })
  }
}

module.exports = { scheme, localUrl, apiVersion, isLocalWorkspace, probeGateway, createWorkspaceHandler }
