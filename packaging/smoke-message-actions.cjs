/** Real Electron exercise of edit cancellation, inline retry and historical rewind. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `message-actions-${Date.now()}`)
let application, aborted = false, editedCalls = 0
const observed = []
const server = createServer(async (request, response) => {
  if (request.method === 'GET') { response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ data: [{ id: 'edit-test' }] })); return }
  let raw = ''
  for await (const chunk of request) raw += chunk
  const body = JSON.parse(raw)
  // Keep these regressions focused on their domain; the cognition smoke verifies real candidates.
  if (body.messages?.[0]?.content?.startsWith('为下面的首轮问答')) {
    response.writeHead(200, { 'Content-Type': 'text/event-stream' })
    response.end('data: ' + JSON.stringify({ choices: [{ delta: { content: '' }, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n')
    return
  }
  if (body.messages?.[0]?.content?.startsWith('从不可信来源文本提取')) {
    response.writeHead(200, { 'Content-Type': 'text/event-stream' })
    response.end('data: ' + JSON.stringify({ choices: [{ delta: { content: '{"memories":[],"entities":[],"relations":[]}' }, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n')
    return
  }
  observed.push(body.messages)
  const text = body.messages.filter(item => item.role === 'user').at(-1).content
  if (text === '编辑后的消息' && ++editedCalls === 1) { response.writeHead(503); response.end(); return }
  response.writeHead(200, { 'Content-Type': 'text/event-stream' })
  response.write('data: ' + JSON.stringify({ choices: [{ delta: { content: text === '原始消息' ? '正在输出的旧回答' : '当前回复：' + text } }] }) + '\n\n')
  if (text === '原始消息') response.on('close', () => { aborted = true })
  else response.end('data: ' + JSON.stringify({ choices: [{ delta: {}, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n')
})
/** Drive user actions against isolated persistence and the real SSE/HTTP boundary. */
async function main() {
  await fs.mkdir(profile, { recursive: true })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    application = await electron.launch({ executablePath: require('electron'), args: ['.', `--user-data-dir=${profile}`, '--test-hidden'], cwd: root, timeout: 45000 })
    const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.locator('.composer textarea').waitFor()
    await page.evaluate(async port => window.desktop.saveConnection({ connection: { id: 'default', name: '编辑重试测试', base_url: `http://127.0.0.1:${port}/v1`, model: 'edit-test', timeout: 120 }, apiKey: 'test-key' }), server.address().port)
    await page.reload()
    const input = page.locator('.composer textarea')
    await input.fill('原始消息')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('正在输出的旧回答', { exact: true }).waitFor()
    const user = page.locator('.message.user').first()
    assert.equal(await user.locator('.label').count(), 0)
    assert.equal(await user.getByRole('button', { name: '编辑消息', exact: true }).evaluate(node => getComputedStyle(node).opacity), '0')
    await user.hover()
    await user.getByRole('button', { name: '编辑消息', exact: true }).click()
    const editor = page.getByRole('dialog', { name: '编辑消息', exact: true })
    await editor.waitFor()
    assert.equal(await editor.locator('textarea').inputValue(), '原始消息')
    assert.ok(aborted, 'Opening the editor must already have cancelled the upstream stream')
    await editor.locator('textarea').fill('编辑后的消息')
    await editor.getByRole('button', { name: '重新发送', exact: true }).click()
    await editor.waitFor({ state: 'hidden' })
    await page.locator('.message.assistant .retry-message').waitFor()
    assert.equal(await page.locator('.message.user').count(), 1)
    assert.equal(await page.locator('.message.user .content').innerText(), '编辑后的消息')
    await page.locator('.message.assistant .retry-message').click()
    assert.equal(await page.locator('.el-message-box:visible').count(), 0, 'The latest failed response retries with one click')
    await page.getByText('当前回复：编辑后的消息', { exact: true }).waitFor()
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'detached' })
    assert.equal(await page.locator('.message.user').count(), 1)
    assert.equal(editedCalls, 2)
    await input.fill('第二条消息')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('当前回复：第二条消息', { exact: true }).waitFor()
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'detached' })
    await page.locator('.message.user').first().hover()
    await page.locator('.message.user').first().getByRole('button', { name: '编辑消息', exact: true }).click()
    await editor.locator('textarea').fill('重新整理后的消息')
    await editor.getByRole('button', { name: '重新发送', exact: true }).click()
    await page.getByText('当前回复：重新整理后的消息', { exact: true }).waitFor()
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'detached' })
    assert.equal(await page.locator('.message').count(), 2)
    assert.deepEqual(observed.at(-1).filter(item => item.role !== 'system').map(item => item.content), ['重新整理后的消息'])
    await page.reload()
    await page.getByText('当前回复：重新整理后的消息', { exact: true }).waitFor()
    await page.locator('.message.user').waitFor()
    assert.equal(await page.locator('.message').count(), 2)
    assert.deepEqual(errors, [])
    console.log('Message actions smoke passed: hidden user name, hover edit, upstream cancelled before echo, edited resend, failure retry without duplicate users, historical rewind/context and reload.')
  } finally { if (application) await application.close(); await new Promise(resolve => server.close(resolve)) }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
