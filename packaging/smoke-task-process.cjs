/** Real streamed reasoning/tool progress shares one disclosure and collapses on every terminal state. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `task-process-${Date.now()}`)
let application, liveResponse
/** Emit one actual compatible provider delta. */
function delta(response, value, finish_reason = null) { response.write('data: ' + JSON.stringify({ choices: [{ delta: value, finish_reason }] }) + '\n\n') }
const server = createServer(async (request, response) => {
  if (request.method === 'GET') { response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ data: [{ id: 'process-test' }] })); return }
  let raw = ''
  for await (const chunk of request) raw += chunk
  const body = JSON.parse(raw)
  const user = body.messages.filter(item => item.role === 'user').at(-1).content
  if (user === '失败测试') { response.writeHead(503); response.end(); return }
  response.writeHead(200, { 'Content-Type': 'text/event-stream' })
  if (body.messages?.[0]?.content?.startsWith('为下面的首轮问答')) {
    response.end('data: ' + JSON.stringify({ choices: [{ delta: { content: '' }, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n')
    return
  }
  if (body.messages[0].content.startsWith('从不可信来源文本提取')) { delta(response, { content: '{"memories":[],"entities":[],"relations":[]}' }, 'stop'); response.end('data: [DONE]\n\n'); return }
  if (user === '过程测试' && body.messages.at(-1).role !== 'tool') {
    delta(response, { reasoning_content: '这是实际流式推理摘要', tool_calls: [{ index: 0, id: 'clock', type: 'function', function: { name: 'current_time', arguments: '{}' } }] }, 'tool_calls')
    response.end('data: [DONE]\n\n'); return
  }
  delta(response, { content: user === '停止测试' ? '等待停止' : '正式回复保持可见' })
  liveResponse = response
})

/** Exercise actual task statuses instead of toggling a mock component's props. */
async function main() {
  await fs.mkdir(profile, { recursive: true })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    application = await electron.launch({ executablePath: require('electron'), args: ['.', `--user-data-dir=${profile}`, '--test-hidden'], cwd: root, timeout: 45000 })
    const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.locator('.composer textarea').waitFor()
    await page.evaluate(async port => window.desktop.saveConnection({ connection: { id: 'default', name: '任务过程测试', base_url: `http://127.0.0.1:${port}/v1`, model: 'process-test', timeout: 120 }, apiKey: 'test-key' }), server.address().port)
    await page.evaluate(async () => { const runtime = await window.desktop.getRuntime(); const headers = { Authorization: `Bearer ${runtime.token}`, 'Content-Type': 'application/json' }; const settings = await (await fetch(runtime.baseUrl + '/settings', { headers })).json(); const response = await fetch(runtime.baseUrl + '/settings', { method: 'PUT', headers, body: JSON.stringify({ ...settings, tools_enabled: true }) }); if (!response.ok) throw new Error(await response.text()) })
    await page.reload()
    const input = page.locator('.composer textarea')
    await input.fill('过程测试')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    let assistant = page.locator('.message.assistant').last()
    await assistant.getByText('正式回复保持可见', { exact: true }).waitFor()
    const process = assistant.locator('.task-process')
    assert.equal(await process.getAttribute('open'), '')
    await process.getByText('这是实际流式推理摘要', { exact: true }).waitFor()
    assert.match(await process.locator('.process-details').innerText(), /current_time/)
    assert.equal(await assistant.locator('details.task-process').count(), 1)
    assert.equal(await process.getByRole('button', { name: '收起任务过程', exact: true }).count(), 0)
    const heading = process.locator(':scope > summary')
    await heading.click()
    const longProgress = '后续推理不会强行展开\n' + '用于验证长任务收起按钮的推理记录\n'.repeat(80)
    delta(liveResponse, { reasoning_content: longProgress, content: '，正文继续更新' })
    await assistant.locator('.content').filter({ hasText: '正文继续更新' }).waitFor()
    assert.equal(await process.getAttribute('open'), null)
    await heading.click()
    delta(liveResponse, {}, 'stop'); liveResponse.end('data: [DONE]\n\n')
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'detached' })
    assert.equal(await process.getAttribute('open'), null)
    assert.equal(await process.locator('.process-details').count(), 0)
    assert.match(await assistant.locator('.content').innerText(), /正文继续更新/)
    await heading.click()
    await process.getByText(/后续推理不会强行展开/).waitFor()
    const collapse = process.getByRole('button', { name: '收起任务过程', exact: true })
    await collapse.waitFor()
    const cornerBefore = await collapse.boundingBox()
    await process.locator('.process-details').evaluate(element => { element.scrollTop = element.scrollHeight })
    assert.deepEqual(await collapse.boundingBox(), cornerBefore)
    await collapse.click()
    await collapse.waitFor({ state: 'detached' })
    assert.equal(await process.getAttribute('open'), null)
    await page.reload()
    await page.locator('.message.assistant .task-process').waitFor()
    assert.equal(await page.locator('.task-process[open]').count(), 0)
    await input.fill('停止测试')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('等待停止', { exact: true }).waitFor()
    await page.getByRole('button', { name: '停止任务', exact: true }).click()
    await page.locator('.message.assistant').last().locator('.retry-message').waitFor()
    assert.equal(await page.locator('.message.assistant').last().locator('.task-process').getAttribute('open'), null)
    await input.fill('失败测试')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    assistant = page.locator('.message.assistant').last()
    await assistant.locator('.retry-message').waitFor()
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'detached' })
    assert.equal(await assistant.locator('.task-process').getAttribute('open'), null)
    assert.equal(await assistant.locator('.process-details').count(), 0)
    await assistant.locator('.task-process > summary').click()
    await assistant.locator('.process-details .error').waitFor()
    assert.deepEqual(errors, [])
    console.log('Task process smoke passed: one fold for reasoning and actual tools, manual collapse retained during streaming, terminal auto-collapse, reload, failure detail and retry entry.')
  } finally { if (application) await application.close(); await new Promise(resolve => server.close(resolve)) }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
