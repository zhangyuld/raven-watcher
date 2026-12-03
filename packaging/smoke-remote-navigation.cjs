/** Exercise the Wails remote renderer against delayed responses without contacting a real host. */
const assert = require('node:assert/strict')
const { execFileSync } = require('node:child_process')
const { createReadStream } = require('node:fs')
const { stat } = require('node:fs/promises')
const { createServer } = require('node:http')
const path = require('node:path')
const { chromium } = require('playwright')

const root = path.resolve(__dirname, '..')
const frontend = path.join(root, 'frontend', 'dist')
const python = path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
const settings = JSON.parse(execFileSync(python, ['-c', 'from app.contracts import Settings; print(Settings().model_dump_json())'], {
  cwd: path.join(root, 'backend'), encoding: 'utf8', env: { ...process.env, PYTHONUTF8: '1' },
}))
const ids = ['a', 'b', 'c']
const conversations = ids.map(id => ({ id, title: '对话 ' + id.toUpperCase(), updated_at: '2026-11-24T09:00:00Z', persona_id: '',
  connection_id: '', model: '', is_pinned: false }))
const pages = Object.fromEntries(ids.map(id => [id, { next_cursor: null, has_more: false, items: Array.from({ length: 14 }, (_, n) => ({
  id: id + n, content: id.toUpperCase() + ' 消息 ' + n, role: 'user', reasoning: '', error: '', status: 'completed', activities: [],
})) }]))
const pending = new Map()
const hits = new Map()

/** Pause a specific API response until the UI has rendered or navigation has moved on. */
function delay(route) {
  let release
  const wait = new Promise(resolve => { release = resolve })
  const done = () => { pending.delete(route); release() }
  pending.set(route, { wait, done })
  return done
}

const fallback = { memory_enabled: true, graph_enabled: true }
const api = {
  '/remote/session': { baseUrl: '/api', csrf: 'fixture', version: 'test', account: { id: 'tester', username: 'tester', name: '测试', admin: true } },
  '/api/settings': settings,
  '/api/chat-drafts': {},
  '/api/conversations': conversations,
  '/api/tools': [],
  '/api/skills': [],
  '/api/knowledge/libraries': [],
  '/api/cognition/settings': fallback,
}
const server = createServer(async (req, res) => {
  const { pathname } = new URL(req.url, 'http://localhost')
  if (pathname === '/remote/task-notices') { res.writeHead(401).end(); return }
  if (pathname.startsWith('/api/') || pathname.startsWith('/remote/')) {
    hits.set(pathname, (hits.get(pathname) ?? 0) + 1)
    req.resume()
    await pending.get(pathname)?.wait
    const match = /^\/api\/conversations\/([abc])\/messages$/.exec(pathname)
    res.writeHead(200, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify(match ? pages[match[1]] : (api[pathname] ?? null)))
    return
  }
  const relative = pathname === '/' ? 'index.html' : pathname.slice(1)
  if (!/^(index\.html|assets\/[a-zA-Z0-9_.-]+)$/.test(relative)) { res.writeHead(404).end(); return }
  const asset = path.join(frontend, relative)
  if (!await stat(asset).then(value => value.isFile(), () => false)) { res.writeHead(404).end(); return }
  res.writeHead(200, { 'Content-Type': { '.js': 'application/javascript', '.css': 'text/css', '.html': 'text/html' }[path.extname(asset)] ?? 'application/octet-stream' })
  createReadStream(asset).pipe(res)
})

/** Assert navigation finishes while fixtures are still blocked on the server. */
async function verify(browser, origin) {
  const page = await browser.newPage({ viewport: { width: 1240, height: 700 } })
  await page.addInitScript(() => {
    window.runtime = { WindowIsMaximised: async () => false, EventsOn: () => () => {} }
    window.go = { main: { App: { Reconnect: async () => {} } } }
  })
  await page.addInitScript({ path: path.join(root, 'desktop/wails-remote/shell/bridge.js') })
  const message = (id, n = 13) => page.locator(`[data-message-id="${id}${n}"]`)
  const messageRequest = id => request => new URL(request.url()).pathname === `/api/conversations/${id}/messages`
  const open = id => page.getByRole('button', { name: '对话 ' + id.toUpperCase(), exact: true }).click()
  const wait = { timeout: 3000 }
  try {
    await page.goto(origin)
    await message('a').waitFor(wait)
    assert.equal(hits.get('/api/skills') ?? 0, 0)
    await page.locator('.message-list').evaluate(async el => {
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
      el.scrollTop = 60
    })
    assert.equal(await page.locator('.message-list').evaluate(el => el.scrollTop), 60)

    const releaseB = delay('/api/conversations/b/messages')
    const bRequested = page.waitForRequest(messageRequest('b'), wait)
    const listCalls = hits.get('/api/conversations')
    await open('b')
    await bRequested
    assert.equal(await message('a').count(), 0)
    assert.equal(await message('b').count(), 0)
    assert.equal(hits.get('/api/conversations'), listCalls)

    const releaseA = delay('/api/conversations/a/messages')
    const aRequested = page.waitForRequest(messageRequest('a'), wait)
    await open('a')
    await aRequested
    await message('a').waitFor(wait)
    await page.waitForFunction(() => document.querySelector('.message-list')?.scrollTop === 60, undefined, wait)
    const lateB = page.waitForResponse(messageRequest('b'), wait)
    const currentA = page.waitForResponse(messageRequest('a'), wait)
    pages.a.items.at(-1).content = 'A 改动 13'
    releaseB()
    releaseA()
    await Promise.all([lateB, currentA])
    assert.equal(await message('b').count(), 0)
    await message('a').getByText('A 改动 13', { exact: true }).waitFor(wait)

    const run = { id: 'fixture-run', message_id: 'fixture-reply', status: 'running', connection_id: '', connection_name: '测试', model: '测试模型' }
    const releaseRun = delay('/api/runs/fixture-run/poll')
    api['/api/conversations/a/active-run'] = run
    const requestedRun = page.waitForRequest(request => new URL(request.url()).pathname === '/api/runs/fixture-run/poll', wait)
    await page.getByRole('button', { name: '刷新当前对话', exact: true }).click()
    await requestedRun

    const releaseSettings = delay('/api/settings')
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await page.getByText('基础配置', { exact: true }).waitFor(wait)
    assert.equal(await page.getByText('桌宠', { exact: true }).count(), 0)
    const prompt = page.getByRole('textbox', { name: '通用提示词' })
    await prompt.waitFor(wait)
    assert.deepEqual(await page.evaluate(() => performance.getEntriesByType('resource').filter(entry =>
      /\/(GraphWorkspace|KnowledgeWorkspace|CognitionWorkspace)-[^/]+\.js$/.test(entry.name)).map(entry => entry.name)), [])
    await prompt.fill('远程端未保存的设置草稿')
    const reply = { id: 'fixture-reply', content: '在设置页期间完成的回复', role: 'assistant', reasoning: '', error: '', status: 'completed', activities: [] }
    api['/api/runs/fixture-run/poll'] = { cursor: 1, changed: true, terminal: true, run: { ...run, status: 'completed' }, messages: [reply] }
    api['/api/conversations/a/active-run'] = null
    pages.a.items.push(reply)
    releaseRun()
    await page.getByRole('link', { name: /返回对话/ }).click()
    await message('a').waitFor(wait)
    await page.getByText('在设置页期间完成的回复', { exact: true }).waitFor(wait)
    assert.equal(await page.locator('[data-message-id="fixture-reply"]').count(), 1)
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await prompt.waitFor(wait)
    assert.equal(await prompt.inputValue(), '远程端未保存的设置草稿')
    releaseSettings()
  } finally {
    for (const { done } of pending.values()) done()
    delete api['/api/conversations/a/active-run']
    delete api['/api/runs/fixture-run/poll']
    pages.a.items = pages.a.items.filter(item => item.id !== 'fixture-reply')
    pages.a.items.at(-1).content = 'A 消息 13'
    await page.close()
  }
}

;(async () => {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const browser = await chromium.launch({ channel: process.env.RAVEN_TEST_BROWSER || 'chrome', headless: true })
  try {
    await verify(browser, `http://127.0.0.1:${server.address().port}/`)
    console.log('Remote navigation passed: cached history and scroll, cold and late responses, settings draft, active reply.')
  } finally { await browser.close() }
})().catch(error => { console.error(error); process.exitCode = 1 }).finally(() => { server.closeAllConnections(); server.close() })
