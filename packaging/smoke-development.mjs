/** Test actual Vite HMR, source-triggered restarts, local auth and owned-process cleanup. */
import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createRequire } from 'node:module'
import { createServer } from 'node:http'
import { spawn } from 'node:child_process'
import { chromium } from 'playwright'
import { startDevelopment } from './development.mjs'

const require = createRequire(import.meta.url)
const { developmentUrl } = require('../desktop/development.cjs')
const root = fileURLToPath(new URL('../', import.meta.url))
const identity = `dev-smoke-${Date.now()}`
const fixture = path.join(root, 'frontend/src', `__${identity}`)
const desktopProbe = path.join(root, 'desktop', `__${identity}.cjs`)
const backendProbe = path.join(root, 'backend/app', `__${identity}.py`)
const events = [], debuggers = new Map()
let controller, browser, page, cli
let streamClosed = false
const model = createServer(async (request, response) => {
  if (request.url.endsWith('/models')) { response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ data: [{ id: 'dev-chat' }] })); return }
  for await (const _chunk of request) { /* Drain only test input. */ }
  response.setHeader('Content-Type', 'text/event-stream')
  response.write('data: ' + JSON.stringify({ choices: [{ delta: { content: 'dev stream chunk' } }] }) + '\n\n')
  response.on('close', () => { streamClosed = true })
})

/** Wait only for a bounded observable state, with a useful failure message. */
async function until(predicate, description, timeout = 30000) {
  const deadline = Date.now() + timeout
  while (!predicate()) { if (Date.now() > deadline) throw new Error(`Timed out: ${description}`); await new Promise(resolve => setTimeout(resolve, 100)) }
}

/** Attach to the current renderer after a real Electron restart. */
async function connect() {
  const ready = events.filter(event => event.type === 'desktop-ready').at(-1)
  await until(() => debuggers.has(ready.pid), 'Electron test debugger')
  browser = await chromium.connectOverCDP(debuggers.get(ready.pid))
  page = browser.contexts()[0].pages()[0]
  await require('./test-account-login.cjs').ensureAccount(page)
  page.on('pageerror', error => console.error('Development renderer:', error.message))
  await page.locator('.composer textarea').waitFor()
  return ready
}

/** Assert loopback APIs have actually stopped accepting connections. */
async function assertOffline(url) {
  const deadline = Date.now() + 4000
  while (Date.now() < deadline) {
    try { await fetch(url + '/health', { signal: AbortSignal.timeout(750) }) }
    catch { return }
    await new Promise(resolve => setTimeout(resolve, 100))
  }
  throw new Error(`Owned backend still accepts connections after shutdown: ${url}`)
}

/** Exercise the development controller without a build or a published application package. */
async function main() {
  await new Promise(resolve => model.listen(0, '127.0.0.1', resolve))
  assert.equal(developmentUrl(true, 'https://example.com'), '', 'Packaged apps ignore development URLs')
  assert.throws(() => developmentUrl(false, 'http://127.0.0.1:5173/other'))
  assert.throws(() => developmentUrl(false, 'https://example.com/'))
  await fs.mkdir(fixture)
  await fs.writeFile(path.join(fixture, 'Probe.vue'), '<template><div id="raven-hmr-probe">hmr-before</div></template>')
  await fs.writeFile(path.join(fixture, 'mount.ts'), "import { createApp } from 'vue'; import Probe from './Probe.vue'; const area = document.createElement('div'); document.body.append(area); createApp(Probe).mount(area)")
  await fs.writeFile(desktopProbe, '/** Isolated restart probe. */\n')
  await fs.writeFile(backendProbe, '"""Isolated restart probe."""\n')
  try {
    controller = await startDevelopment({ args: [`--user-data-dir=${path.join(root, '.cache', identity)}`, '--test-hidden', '--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1'], onEvent(event) {
      events.push(event)
      if (event.type === 'desktop-started') {
        let stderr = ''
        event.child.stderr.on('data', chunk => { stderr += chunk; const match = stderr.match(/DevTools listening on (ws:\/\/[^\s]+)/); if (match) debuggers.set(event.pid, match[1]) })
      }
    } })
    await until(() => events.some(event => event.type === 'desktop-ready'), 'first desktop ready')
    const first = await connect()
    assert.equal(new URL(page.url()).origin, new URL(controller.url).origin)
    assert.notEqual(new URL(first.backendUrl).origin, new URL(controller.url).origin)
    assert.equal(await page.evaluate(async () => { const runtime = await window.desktop.getRuntime(); return (await fetch(runtime.baseUrl + '/health', { headers: { Authorization: `Bearer ${runtime.token}` } })).status }), 200)
    assert.equal(await page.evaluate(async () => { const runtime = await window.desktop.getRuntime(); return (await fetch(runtime.baseUrl + '/health')).status }), 401)
    await page.evaluate(async port => { await window.desktop.saveConnection({ connection: { id: 'default', name: '开发联调', model: 'dev-chat', base_url: `http://127.0.0.1:${port}/v1`, timeout: 120 }, apiKey: 'development-test-only' }) }, model.address().port)
    await page.reload()
    await page.locator('.composer textarea').fill('开发模式流式测试')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.locator('.message.assistant .content').filter({ hasText: 'dev stream chunk' }).waitFor()
    await page.getByRole('button', { name: '停止任务', exact: true }).click()
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'hidden' })
    assert.ok(streamClosed, 'Cross-origin SSE must remain incremental and cancel the model connection')
    const messages = []
    page.on('console', message => messages.push(message.text()))
    await page.evaluate(async directory => { window.__hmrSession = 'retained'; await import(`/src/${directory}/mount.ts`) }, path.basename(fixture))
    await page.locator('#raven-hmr-probe').filter({ hasText: 'hmr-before' }).waitFor()
    const count = events.filter(event => event.type === 'desktop-started').length
    await fs.writeFile(path.join(fixture, 'Probe.vue'), '<template><div id="raven-hmr-probe">hmr-after</div></template>')
    await page.locator('#raven-hmr-probe').filter({ hasText: 'hmr-after' }).waitFor({ timeout: 15000 })
    assert.equal(await page.evaluate(() => window.__hmrSession), 'retained', 'Vue HMR must not reload the entire document')
    assert.equal(events.filter(event => event.type === 'desktop-started').length, count, 'Vue changes must not restart Electron')
    assert.ok(!messages.some(message => /Content Security Policy.*connect-src|CORS policy/.test(message)))
    await page.locator('.composer textarea').fill('安全重启等待测试')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.locator('.message.assistant .content').last().filter({ hasText: 'dev stream chunk' }).waitFor()
    await fs.appendFile(desktopProbe, '// restart one\n// restart two\n')
    await until(() => events.some(event => event.type === 'restart-deferred'), 'restart deferred during active model stream')
    assert.equal(events.filter(event => event.type === 'desktop-ready').length, 1, 'A real source change must not interrupt an active query')
    await page.getByRole('button', { name: '停止任务', exact: true }).click()
    await until(() => events.filter(event => event.type === 'desktop-ready').length === 2, 'desktop source restart')
    const second = await connect()
    assert.notEqual(second.pid, first.pid)
    assert.notEqual(second.backendPid, first.backendPid)
    await assertOffline(first.backendUrl)
    await fs.appendFile(backendProbe, '# backend restart\n')
    await until(() => events.filter(event => event.type === 'desktop-ready').length === 3, 'Python source restart')
    const third = await connect()
    assert.notEqual(third.backendPid, second.backendPid)
    await assertOffline(second.backendUrl)
    // Request actual native window close, the same app.quit path used by the tray menu.
    await page.evaluate(() => window.close())
    assert.equal(await Promise.race([controller.closed, new Promise((_, reject) => setTimeout(() => reject(new Error('Development did not close with Electron')), 15000))]), 0)
    await assertOffline(third.backendUrl)
    await assert.rejects(fetch(controller.url, { signal: AbortSignal.timeout(1500) }))
    const signalEvents = []
    controller = await startDevelopment({ args: [`--user-data-dir=${path.join(root, '.cache', identity)}`, '--test-hidden'], onEvent: event => signalEvents.push(event) })
    await until(() => signalEvents.some(event => event.type === 'desktop-ready'), 'signal-cleanup desktop')
    const signalBackend = signalEvents.find(event => event.type === 'desktop-ready').backendUrl
    process.emit('SIGINT')
    assert.equal(await controller.closed, 0)
    await assertOffline(signalBackend)
    await assert.rejects(fetch(controller.url, { signal: AbortSignal.timeout(1500) }))
    let output = '', errors = ''
    cli = spawn(process.execPath, ['packaging/dev.mjs', `--user-data-dir=${path.join(root, '.cache', identity)}`, '--test-hidden', '--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1'], { cwd: root, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] })
    const cliExit = new Promise(resolve => cli.once('exit', resolve))
    cli.stdout.on('data', chunk => { output += chunk })
    cli.stderr.on('data', chunk => { errors += chunk })
    await until(() => output.includes('Electron 已就绪') && errors.includes('DevTools listening on'), 'CLI desktop ready')
    const cliVite = output.match(/http:\/\/127\.0\.0\.1:\d+\//)[0]
    browser = await chromium.connectOverCDP(errors.match(/DevTools listening on (ws:\/\/[^\s]+)/)[1])
    page = browser.contexts()[0].pages()[0]
    await require('./test-account-login.cjs').ensureAccount(page)
    await page.locator('.composer textarea').waitFor()
    const cliBackend = await page.evaluate(async () => (await window.desktop.getRuntime()).baseUrl)
    cli.stdin.end()
    assert.equal(await cliExit, 0, 'Closing the launcher parent pipe must cleanly stop the actual CLI')
    await assertOffline(cliBackend)
    await assert.rejects(fetch(cliVite, { signal: AbortSignal.timeout(1500) }))
    console.log('Development smoke passed: Vite-first startup, Vue HMR without reload, scoped CORS/auth, incremental SSE/stop, desktop/Python restarts, old backend cleanup, app exit, SIGINT and actual CLI parent-pipe cleanup.')
  } finally {
    await controller?.close()
    if (cli && cli.exitCode === null) cli.kill()
    await fs.rm(path.join(fixture, 'Probe.vue'), { force: true })
    await fs.rm(path.join(fixture, 'mount.ts'), { force: true })
    await fs.rmdir(fixture)
    await fs.rm(desktopProbe, { force: true })
    await fs.rm(backendProbe, { force: true })
    model.closeAllConnections(); await new Promise(resolve => model.close(resolve))
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
