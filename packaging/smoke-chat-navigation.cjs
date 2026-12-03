/** Exercise independent background tasks, switch isolation and grouped deletion in real Electron. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `chat-navigation-${Date.now()}`)
const outputs = new Map(), cancelled = new Set(), calls = []
let application
/** Emit a provider chunk without using any external model or user credential. */
function chunk(response, content, done = false) {
  response.write('data: ' + JSON.stringify({ choices: [{ delta: { content }, ...(done ? { finish_reason: 'stop' } : {}) }] }) + '\n\n')
  if (done) response.end('data: [DONE]\n\n')
}
const server = createServer(async (request, response) => {
  if (request.method === 'GET') { response.end(JSON.stringify({ data: [{ id: 'mock' }] })); return }
  let raw = ''; for await (const part of request) raw += part
  const body = JSON.parse(raw)
  response.writeHead(200, { 'Content-Type': 'text/event-stream' })
  if (body.messages[0].content.startsWith('为下面的首轮问答')) { chunk(response, '', true); return }
  if (body.messages[0].content.startsWith('从不可信来源文本提取')) { chunk(response, '{"memories":[],"entities":[],"relations":[]}', true); return }
  const text = body.messages.filter(item => item.role === 'user').at(-1).content
  calls.push(text)
  if (text.startsWith('后台')) {
    outputs.set(text, response)
    response.on('close', () => { if (!response.writableEnded) cancelled.add(text) })
    chunk(response, text + '部分')
  } else chunk(response, '答复：' + text, true)
})
/** Run synthetic user actions against the same code used by the desktop release. */
async function main() {
  await fs.mkdir(profile, { recursive: true })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    application = await electron.launch({ executablePath: require('electron'), args: ['.', `--user-data-dir=${profile}`, '--test-hidden'], cwd: root, timeout: 60000 })
    const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
    page.setDefaultTimeout(15000)
    const errors = []; page.on('pageerror', error => errors.push(error.message))
    await page.locator('.composer textarea').waitFor()
    await page.evaluate(async port => {
      await window.desktop.saveConnection({ connection: { id: 'default', name: '导航测试', base_url: `http://127.0.0.1:${port}/v1`, model: 'mock' }, apiKey: 'synthetic-key' })
    }, server.address().port)
    await page.reload()
    const input = page.locator('.composer textarea')
    await page.waitForFunction(() => !document.querySelector('.composer textarea')?.disabled)
    await input.fill('后台A')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('后台A部分', { exact: true }).waitFor()
    await input.fill('A的草稿')
    await page.locator('.conversations > .create').click()
    await page.waitForFunction(() => document.querySelectorAll('.message').length === 0 && !document.querySelector('.composer textarea')?.disabled)
    assert.equal(cancelled.has('后台A'), false)
    await input.fill('后台B')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('后台B部分', { exact: true }).waitFor()
    await input.fill('B的草稿')
    await page.locator('.conversation-row').getByRole('button', { name: '后台A', exact: true }).click()
    await page.getByText('后台A部分', { exact: true }).waitFor()
    assert.equal(await input.inputValue(), 'A的草稿')
    assert.equal(await page.getByText('后台B部分', { exact: true }).count(), 0)
    assert.equal(cancelled.size, 0)
    chunk(outputs.get('后台B'), '完成B', true)
    await page.getByRole('button', { name: '刷新当前对话', exact: true }).click()
    await page.getByText('后台A部分', { exact: true }).waitFor()
    assert.equal(cancelled.size, 0)
    assert.equal(calls.filter(text => text === '后台A').length, 1)
    chunk(outputs.get('后台A'), '完成A', true)
    await page.getByText('后台A部分完成A', { exact: true }).waitFor()
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'hidden' })
    await page.locator('.conversation-row').getByRole('button', { name: '后台B', exact: true }).click()
    await page.getByText('后台B部分完成B', { exact: true }).waitFor()
    assert.equal(await input.inputValue(), 'B的草稿')
    await input.fill('保留后一轮')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('答复：保留后一轮', { exact: true }).waitFor()
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'hidden' })
    const first = page.locator('.message.user').first()
    await first.hover()
    await first.getByRole('button', { name: '删除消息组', exact: true }).click()
    assert.equal(await page.locator('.message.is-selected').count(), 2)
    await page.getByRole('button', { name: '删除所选', exact: true }).click()
    await page.getByRole('dialog', { name: '删除消息', exact: true }).getByRole('button', { name: '取消', exact: true }).click()
    assert.equal(await page.locator('.message').count(), 4)
    await page.getByRole('button', { name: '删除所选', exact: true }).click()
    await page.getByRole('dialog', { name: '删除消息', exact: true }).getByRole('button', { name: '删除', exact: true }).click()
    await page.waitForFunction(() => document.querySelectorAll('.message').length === 2 && !document.querySelector('.message-selection'))
    assert.equal(await page.getByText('后台B部分完成B', { exact: true }).count(), 0)
    await page.getByText('答复：保留后一轮', { exact: true }).waitFor()
    await page.locator('.message-list').click({ button: 'right', position: { x: 10, y: 10 } })
    assert.equal(await page.locator('.chat-refresh-menu').count(), 0)
    await page.screenshot({ path: path.join(root, '.cache/chat-navigation-desktop.png') })
    await page.reload()
    await page.getByText('答复：保留后一轮', { exact: true }).waitFor()
    assert.equal(await page.locator('.message').count(), 2)
    assert.deepEqual(errors, [])
    console.log('Chat navigation passed: independent A/B tasks, observer-only switches/refresh, no duplicate calls or mixed output, per-chat drafts, grouped deletion/cancel, retained later history and reload.')
  } finally {
    if (application) await application.close()
    server.closeAllConnections(); await new Promise(resolve => server.close(resolve))
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
