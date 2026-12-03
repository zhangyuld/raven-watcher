/** Durable routed input and one centered width contract for every settings module. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `chat-drafts-${Date.now()}`)
let application, page, held
const errors = []
const server = createServer(async (request, response) => {
  if (request.method === 'GET') { response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ data: [{ id: 'draft-model' }] })); return }
  let raw = ''; for await (const chunk of request) raw += chunk
  const body = JSON.parse(raw)
  response.writeHead(200, { 'Content-Type': 'text/event-stream' })
  const finish = text => response.end('data: ' + JSON.stringify({ choices: [{ delta: { content: text }, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n')
  if (body.messages[0].content.startsWith('为下面的首轮问答')) { finish(''); return }
  if (body.messages[0].content.startsWith('从不可信来源文本提取')) { finish('{"memories":[],"entities":[],"relations":[]}'); return }
  if (body.messages.filter(item => item.role === 'user').at(-1).content.includes('A未发送')) { held = () => finish('后台完成'); return }
  finish('草稿测试回复')
})
/** Launch the actual application against the same isolated persisted data. */
async function launch() {
  application = await electron.launch({ executablePath: require('electron'), args: ['.', `--user-data-dir=${profile}`, '--test-hidden'], cwd: root, timeout: 45000 })
  page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page); page.setDefaultTimeout(20000)
  page.on('pageerror', error => errors.push(error.message))
  await page.locator('.composer textarea').waitFor()
}
/** Use only the current application's authenticated loopback API. */
async function api(route, method = 'GET', body) {
  return page.evaluate(async ({ route, method, body }) => {
    const runtime = await window.desktop.getRuntime()
    const response = await fetch(runtime.baseUrl + route, { method, headers: { Authorization: `Bearer ${runtime.token}`, 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })
    if (!response.ok) throw new Error(await response.text())
    return response.json()
  }, { route, method, body })
}
/** Wait for SQLite-backed text rather than relying on a debounce delay. */
async function saved(id, text) {
  const deadline = Date.now() + 10000
  while (Date.now() < deadline) { if ((await api('/chat-drafts'))[id]?.text === text) return; await new Promise(resolve => setTimeout(resolve, 50)) }
  throw new Error(`Draft not saved: ${id}`)
}
/** Wait for routed input restoration, including configuration loading. */
async function inputValue(text) {
  await page.waitForFunction(expected => {
    const input = document.querySelector('.composer textarea, .composer [contenteditable="true"]')
    if (!input || input.disabled) return false
    if (input instanceof HTMLTextAreaElement) return input.value === expected
    const copy = input.cloneNode(true)
    copy.querySelectorAll('[data-capability]').forEach(chip => chip.remove())
    return copy.textContent === expected
  }, text)
}
async function main() {
  await fs.mkdir(profile, { recursive: true })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    await launch()
    await page.evaluate(port => window.desktop.saveConnection({ connection: { id: 'default', name: '草稿测试', base_url: `http://127.0.0.1:${port}/v1`, model: 'draft-model', timeout: 120 }, apiKey: 'test-key' }), server.address().port)
    const settings = await api('/settings')
    await api('/settings', 'PUT', { persona: settings.persona, normalize_input: settings.normalize_input, tools_enabled: true })
    await page.reload(); await inputValue('')
    const scratch = '  初始草稿\n保留换行  '
    await page.locator('.composer textarea').fill(scratch); await saved('', scratch)
    await application.close(); application = null; await launch(); await inputValue(scratch)
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('草稿测试回复', { exact: true }).waitFor(); await inputValue('')
    const first = (await api('/conversations'))[0].id
    await api(`/conversations/${first}/title`, 'PUT', { title: '草稿A' })
    await page.locator('.composer textarea').fill('A未发送的正文')
    await page.locator('.capability-trigger').click()
    await page.getByRole('option').filter({ has: page.getByText('current_time', { exact: true }) }).click()
    await page.locator('.chat header').click()
    await saved(first, 'A未发送的正文')
    await page.getByRole('button', { name: '＋ 新建对话', exact: true }).click(); await inputValue('')
    const second = (await api('/conversations'))[0].id
    assert.notEqual(first, second)
    await api(`/conversations/${second}/title`, 'PUT', { title: '草稿B' })
    await page.locator('.composer textarea').fill('B未发送的正文')
    await page.getByRole('button', { name: '设置', exact: true }).click()
    const tabs = ['通用设置', '人格', '模型设置', '联网搜索', '工具', '技能', '知识库', '长期记忆', '知识图谱']
    for (const width of [960, 1280, 1920]) {
      await page.setViewportSize({ width, height: 900 })
      for (const name of tabs) {
        await page.getByRole('tab', { name, exact: true }).click()
        await page.locator('.el-tab-pane:visible .settings-module').waitFor()
        const layout = await page.locator('.settings-tabs > .el-tabs__content > .el-tab-pane:visible').evaluate(node => {
          const module = node.querySelector('.settings-module').getBoundingClientRect(), box = node.getBoundingClientRect(), content = node.closest('.el-tabs__content')
          return { width: module.width, centered: Math.abs(module.x + module.width / 2 - box.x - box.width / 2), scroll: content.scrollWidth, viewport: content.clientWidth }
        })
        assert.ok(layout.width >= 979 && layout.width <= 1441 && layout.centered < 2, `${name}: ${JSON.stringify(layout)}`)
        if (width === 960) assert.ok(layout.scroll > layout.viewport)
      }
    }
    await page.getByRole('link', { name: '← 返回对话', exact: true }).click(); await inputValue('B未发送的正文')
    await page.locator('.conversation-row .item[title="草稿A"]').click(); await inputValue('A未发送的正文')
    await page.locator('.composer .inline-capability').filter({ hasText: 'current_time' }).waitFor()
    await page.reload(); await page.locator('.conversation-row .item[title="草稿A"]').click(); await inputValue('A未发送的正文')
    await page.locator('.composer .inline-capability').filter({ hasText: 'current_time' }).waitFor()
    await page.route('**/chat-drafts/**', route => route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"模拟草稿保存失败"}' }))
    await page.getByRole('textbox', { name: '输入消息', exact: true }).fill('A未发送的临时正文')
    await page.locator('.draft-notice').waitFor()
    await page.locator('.composer textarea').fill('A未发送的正文')
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await page.getByRole('link', { name: '← 返回对话', exact: true }).click(); await inputValue('A未发送的正文')
    await page.unroute('**/chat-drafts/**')
    await page.getByRole('button', { name: '重试草稿保存', exact: true }).click()
    await page.locator('.draft-notice').waitFor({ state: 'hidden' }); await saved(first, 'A未发送的正文')
    await page.route('**/chat/submit', route => route.fulfill({ status: 400, contentType: 'application/json', body: '{"detail":"模拟发送被拒绝"}' }))
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('Error: 模拟发送被拒绝', { exact: true }).waitFor(); await inputValue('A未发送的正文')
    assert.equal((await api('/chat-drafts'))[first].text, 'A未发送的正文')
    await page.unroute('**/chat/submit')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.waitForFunction(() => document.querySelector('.composer textarea')?.value === '')
    assert.equal((await api('/chat-drafts'))[first], undefined)
    await page.getByRole('button', { name: '设置', exact: true }).click()
    assert.ok(held); held(); held = null
    await page.getByRole('link', { name: '← 返回对话', exact: true }).click(); await inputValue('')
    await page.locator('.conversation-row .item[title="草稿B"]').click(); await inputValue('B未发送的正文')
    await application.close(); application = null; await launch()
    await page.locator('.conversation-row .item[title="草稿B"]').click(); await inputValue('B未发送的正文')
    await page.locator('.conversation-row .item[title="草稿B"]').click({ button: 'right' })
    await page.getByRole('menuitem', { name: '删除', exact: true }).click()
    await page.locator('.el-message-box').getByRole('button', { name: '删除', exact: true }).click()
    await page.locator('.conversation-row .item[title="草稿B"]').waitFor({ state: 'detached' })
    assert.equal((await api('/chat-drafts'))[second], undefined)
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await page.getByRole('tab', { name: '通用设置', exact: true }).click()
    await page.screenshot({ path: path.join(root, '.cache/settings-unified-width.png'), animations: 'disabled' })
    assert.deepEqual(errors, [])
    console.log('Chat draft/settings width smoke passed: scratch restart/adoption, per-chat text/references, navigation/reload/restart, rejected-send retention, accepted-send clearing across unmount, all nine tabs centered at 980–1440px and horizontal overflow at narrow widths.')
  } finally { if (held) held(); if (application) await application.close(); server.closeAllConnections(); await new Promise(resolve => server.close(resolve)) }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
