/** Reproduce a superseded initial navigation and retain genuine load-error handling. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
let application, firstRequest, count = 0
const first = new Promise(resolve => { firstRequest = resolve })
const server = createServer((_request, response) => {
  if (++count === 1) { firstRequest(); return }
  response.writeHead(200, { 'Content-Type': 'text/html' }); response.end('<!doctype html><title>Replacement loaded</title>ready')
})
async function main() {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    application = await electron.launch({ executablePath: process.env.AGENT_PACKAGED_APP || require('electron'), args: [...(process.env.AGENT_PACKAGED_APP ? [] : ['.']), `--user-data-dir=${path.join(root, '.cache', 'window-load-' + Date.now())}`, '--test-hidden'], cwd: root, timeout: 45000 })
    const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
    await page.locator('.composer textarea').waitFor()
    if (!process.env.AGENT_PACKAGED_APP) {
      await application.evaluate(({ BrowserWindow }) => {
        const contents = BrowserWindow.getAllWindows().find(item => !item.webContents.getURL().startsWith('devtools:')).webContents
        globalThis.__devToolsContents = contents
        globalThis.__devToolsOpened = new Promise((resolve,reject) => { const timer=setTimeout(()=>reject(Error('F12 did not open DevTools')),5000);contents.once('devtools-opened',()=>{clearTimeout(timer);resolve(true)}) })
      })
      await application.evaluate(() => { globalThis.__devToolsContents.sendInputEvent({ type: 'keyDown', keyCode: 'F12' }); globalThis.__devToolsContents.sendInputEvent({ type: 'keyUp', keyCode: 'F12' }) })
      await application.evaluate(() => globalThis.__devToolsOpened)
      assert.equal(await application.evaluate(() => globalThis.__devToolsContents.isDevToolsOpened()), true)
      await application.evaluate(() => { globalThis.__devToolsClosed = new Promise((resolve,reject) => {const timer=setTimeout(()=>reject(Error('F12 did not close DevTools')),5000);globalThis.__devToolsContents.once('devtools-closed',()=>{clearTimeout(timer);resolve(true)})}) })
      await application.evaluate(() => { globalThis.__devToolsContents.sendInputEvent({ type: 'keyDown', keyCode: 'F12' }); globalThis.__devToolsContents.sendInputEvent({ type: 'keyUp', keyCode: 'F12' }) })
      await application.evaluate(() => globalThis.__devToolsClosed)
      assert.equal(await application.evaluate(() => globalThis.__devToolsContents.isDevToolsOpened()), false)
    }
    const url = `http://127.0.0.1:${server.address().port}/`
    await application.evaluate(({ BrowserWindow, app }, url) => {
      const localRequire = process.getBuiltinModule('module').createRequire(app.getAppPath() + '/package.json')
      const loader = localRequire(app.getAppPath() + '/desktop/window-loader.cjs')
      globalThis.__loadWindow = new BrowserWindow({ show: false, webPreferences: { sandbox: true } })
      globalThis.__loadResult = loader.loadWorkspace(globalThis.__loadWindow, url).then(() => true)
    }, url)
    await first
    await application.evaluate(async (_electron, url) => { await globalThis.__loadWindow.loadURL(url) }, url)
    assert.ok(await application.evaluate(() => globalThis.__loadResult), 'Canceled initial load must follow the replacement navigation')
    assert.equal(await application.evaluate(() => globalThis.__loadWindow.webContents.getTitle()), 'Replacement loaded')
    const runtime = await page.evaluate(() => window.desktop.getRuntime())
    assert.equal((await fetch(runtime.baseUrl + '/health', { headers: { Authorization: `Bearer ${runtime.token}` } })).status, 200)
    assert.ok(await application.evaluate(async ({ app }) => {
      const localRequire = process.getBuiltinModule('module').createRequire(app.getAppPath() + '/package.json')
      const loader = localRequire(app.getAppPath() + '/desktop/window-loader.cjs')
      try { await loader.loadWorkspace(globalThis.__loadWindow, 'unsupported-raven-test://failure/'); return false }
      catch (error) { return error.code !== 'ERR_ABORTED' }
    }), 'Actual load failures must not be silently swallowed')
    await application.evaluate(() => globalThis.__loadWindow.destroy())
    console.log('Window-load smoke passed: superseded initial navigation, healthy backend and genuine load failure.')
  } finally {
    if (application) await application.close()
    server.closeAllConnections(); await new Promise(resolve => server.close(resolve))
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
