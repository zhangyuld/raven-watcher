/** Distinguish interrupted initial navigation from actual backend or renderer failure. */

/** Accept only the owned workspace document; Vue navigation lives in its hash. @param {string} value @param {string} workspace */
function isWorkspaceUrl(value, workspace) {
  try { const target = new URL(value), expected = new URL(workspace); return target.origin === expected.origin && target.pathname === expected.pathname && !target.username && !target.password }
  catch { return false }
}

/** Wait for a replacement trusted navigation after Chromium cancels an earlier one. @param {Electron.BrowserWindow} window @param {string} url */
async function waitForReplacement(window, url) {
  const contents = window.webContents
  if (!contents.isLoadingMainFrame() && isWorkspaceUrl(contents.getURL(), url)) return
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => finish(new Error('页面重新加载超时，请重试')), 15000)
    /** Remove temporary listeners before settling the current navigation. @param {Error} [error] */
    function finish(error) {
      clearTimeout(timer)
      contents.removeListener('did-finish-load', loaded)
      contents.removeListener('did-fail-load', failed)
      contents.removeListener('destroyed', closed)
      contents.removeListener('render-process-gone', crashed)
      if (error) reject(error); else resolve()
    }
    /** A completed replacement must still be the trusted application document. */
    function loaded() { finish(isWorkspaceUrl(contents.getURL(), url) ? undefined : new Error('页面导航地址无效')) }
    /** Keep subresource errors and canceled navigations separate from genuine main-frame failure. */
    function failed(_event, code, description, _validatedUrl, mainFrame) { if (mainFrame && code !== -3) finish(new Error(`页面加载失败：${description}（${code}）`)) }
    /** Closing the window while loading is a normal application lifecycle action. */
    function closed() { finish() }
    /** Renderer crashes must not be mistaken for a harmless navigation abort. */
    function crashed() { finish(new Error('页面进程异常退出，请重试')) }
    contents.on('did-finish-load', loaded)
    contents.on('did-fail-load', failed)
    contents.once('destroyed', closed)
    contents.once('render-process-gone', crashed)
  })
}

/** Load the workspace without shutting down a healthy backend when a reload supersedes it. @param {Electron.BrowserWindow} window @param {string} url */
async function loadWorkspace(window, url) {
  try { await window.loadURL(url) }
  catch (error) {
    if (window.isDestroyed()) return
    if (error.code !== 'ERR_ABORTED' && error.errno !== -3) throw error
    await waitForReplacement(window, url)
  }
}
module.exports = { loadWorkspace, isWorkspaceUrl }
