/** Exercise memory/graph settings and observed references in a real isolated Electron renderer. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `automatic-admission-smoke-${Date.now()}`)
let application, embeddingCalls = 0, extractionCalls = 0
const memory = { category: '偏好', key: '饮料', content: '喜欢黑咖啡', expires_at: '', quote: '我喜欢黑咖啡' }
const graph = { entities: [{ name: '渡鸦', entity_type: '项目', aliases: ['Raven'], quote: '渡鸦' }, { name: 'Vue3', entity_type: '框架', aliases: [], quote: 'Vue3' }], relations: [{ subject: '渡鸦', predicate: '使用', object: 'Vue3', quote: '渡鸦使用 Vue3' }] }
const server = createServer(async (request, response) => {
  if (request.method === 'GET' && request.url === '/v1/models') { response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ data: [{ id: 'chat-only' }] })); return }
  if (request.method !== 'POST') { response.writeHead(404); response.end(); return }
  if (request.url === '/v1/embeddings') { embeddingCalls++; response.writeHead(500); response.end(); return }
  let raw = ''
  for await (const chunk of request) raw += chunk
  const body = JSON.parse(raw)
  assert.equal(request.headers.authorization, 'Bearer cognition-test-key')
  let delta
  if (body.messages?.[0]?.content?.startsWith('为下面的首轮问答')) {
    response.writeHead(200, { 'Content-Type': 'text/event-stream' })
    response.end('data: ' + JSON.stringify({ choices: [{ delta: { content: '' }, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n')
    return
  }
  if (body.messages[0].content.startsWith('从不可信来源文本提取')) {
    extractionCalls++
    delta = { content: JSON.stringify(body.messages[0].content.includes('本次只提取个人') ? { memories: [memory] } : graph) }
  } else {
    const latest = body.messages.filter(item => item.role === 'user').at(-1).content
    const name = latest.includes('饮料') ? 'memory_search' : latest.includes('什么框架') ? 'graph_search' : ''
    if (body.messages.at(-1).role === 'tool') {
      const result = JSON.parse(body.messages.at(-1).content)
      delta = { content: `根据已确认事实：${name === 'memory_search' ? '你喜欢黑咖啡' : '渡鸦使用 Vue3'} [${result.results[0].citation.label}]。未观测引用 [M999]。` }
    } else if (name && body.tools?.some(item => item.function.name === name)) {
      delta = { tool_calls: [{ index: 0, id: 'cognition-read', type: 'function', function: { name, arguments: JSON.stringify({ query: name === 'memory_search' ? '黑咖啡' : '渡鸦' }) } }] }
    } else delta = { content: '本轮未检索。' }
  }
  response.writeHead(200, { 'Content-Type': 'text/event-stream' })
  response.end('data: ' + JSON.stringify({ choices: [{ delta, finish_reason: delta.tool_calls ? 'tool_calls' : 'stop' }] }) + '\n\ndata: [DONE]\n\n')
})

/** Use only the running test application's authenticated local backend. */
async function api(route, method = 'GET', body) {
  const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
  return page.evaluate(async ({ route, method, body }) => {
    const runtime = await window.desktop.getRuntime()
    const response = await fetch(runtime.baseUrl + route, { method, headers: { Authorization: `Bearer ${runtime.token}`, 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })
    if (!response.ok) throw new Error(await response.text())
    return response.json()
  }, { route, method, body })
}

/** Wait for one exact durable job rather than a previous successful extraction. */
async function completed(id) {
  const deadline = Date.now() + 15000
  while (Date.now() < deadline) {
    const job = (await api('/cognition/extractions')).find(item => item.id === id)
    if (job && !['pending', 'running'].includes(job.status)) { assert.equal(job.status, 'completed', job.error); return job }
    await new Promise(resolve => setTimeout(resolve, 100))
  }
  throw new Error('Extraction did not complete')
}

/** Verify automatic admission, post-edit protection and explicit historical bulk review in the UI. */
async function main() {
  await fs.mkdir(profile, { recursive: true })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    application = await electron.launch({ executablePath: require('electron'), args: ['.', `--user-data-dir=${profile}`, '--test-hidden'], cwd: root, timeout: 45000 })
    const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
    page.setDefaultTimeout(15000)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.locator('.composer textarea').waitFor()
    await page.evaluate(port => window.desktop.saveConnection({ connection: { id: 'default', name: '自动维护测试', base_url: `http://127.0.0.1:${port}/v1`, model: 'chat-only', timeout: 120 }, apiKey: 'cognition-test-key' }), server.address().port)
    await page.reload()
    assert.equal((await api('/cognition/settings')).auto_save_memory, true)
    await page.locator('.composer textarea').fill('我喜欢黑咖啡。渡鸦使用 Vue3。')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('本轮未检索。', { exact: true }).waitFor()
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'detached' })
    const jobs = await api('/cognition/extractions')
    assert.equal(jobs.length, 2)
    for (const job of jobs) assert.equal((await completed(job.id)).admission, 'automatic')
    assert.equal((await api('/cognition/memories?area=candidates')).total, 0)
    assert.equal((await api('/cognition/memories?area=facts')).total, 1)
    assert.equal((await api('/cognition/graph')).relations.length, 1)
    await page.locator('.message.assistant').last().hover()
    await page.getByRole('button', { name: '查看提取结果', exact: true }).click()
    await page.locator('.extraction-results').getByText('自动入库：新增 1 条，更新 0 条，复用 0 条', { exact: true }).waitFor()
    await page.locator('.composer textarea').click()
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await page.getByRole('tab', { name: '长期记忆', exact: true }).click()
    const workspace = page.locator('.cognition-workspace:visible')
    await workspace.locator('.switches .el-switch').nth(2).click()
    await page.waitForFunction(async () => { const runtime = await window.desktop.getRuntime(); return !(await (await fetch(runtime.baseUrl + '/cognition/settings', { headers: { Authorization: `Bearer ${runtime.token}` } })).json()).auto_save_memory })
    const source = (await api('/cognition/sources')).find(item => item.kind === 'message')
    const value = { mode: 'memory', source_kind: 'message', source_id: source.id }
    assert.equal((await completed((await api('/cognition/extractions', 'POST', value)).id)).admission, 'review')
    assert.equal((await api('/cognition/memories?area=candidates')).total, 1)
    await workspace.getByRole('button', { name: '确认全部待审候选', exact: true }).click()
    await page.getByRole('button', { name: '确认全部', exact: true }).click()
    await workspace.getByText('已确认 1 条，跳过 0 条', { exact: true }).waitFor()
    assert.equal((await api('/cognition/memories?area=candidates')).total, 0)
    await workspace.locator('.switches .el-switch').nth(2).click()
    await page.waitForFunction(async () => { const runtime = await window.desktop.getRuntime(); return (await (await fetch(runtime.baseUrl + '/cognition/settings', { headers: { Authorization: `Bearer ${runtime.token}` } })).json()).auto_save_memory })
    const fact = (await api('/cognition/memories?area=facts')).items[0]
    await api('/cognition/memories/' + fact.id, 'PUT', { category: fact.category, key: fact.key.repeat(12), content: '喜欢不加糖黑咖啡', expires_at: '' })
    const protectedJob = await completed((await api('/cognition/extractions', 'POST', value)).id)
    assert.equal(protectedJob.summary.protected, 1)
    assert.equal((await api('/cognition/memories?area=facts')).items[0].content, '喜欢不加糖黑咖啡')
    await workspace.getByRole('button', { name: '刷新', exact: true }).click()
    await workspace.getByText('喜欢不加糖黑咖啡', { exact: true }).waitFor()
    for (const width of [960, 1280]) {
      await page.setViewportSize({ width, height: 900 })
      const row = await workspace.locator('article').first().evaluate(node => {
        const info = node.querySelector('.fact-info').getBoundingClientRect(), actions = node.querySelector('.actions').getBoundingClientRect()
        return { info: info.right, actions: actions.left, right: actions.right, end: node.getBoundingClientRect().right, scroll: node.scrollWidth, width: node.clientWidth }
      })
      assert.ok(row.info <= row.actions && row.right <= row.end && row.scroll <= row.width + 1, JSON.stringify(row))
    }
    await workspace.getByRole('button', { name: '查看来源', exact: true }).click()
    await page.locator('.fact-provenance-popover:visible .evidence pre').filter({ hasText: '喜欢不加糖黑咖啡' }).waitFor()
    await workspace.locator('h2').first().click()
    await page.locator('.fact-provenance-popover:visible').waitFor({ state: 'hidden' })
    await workspace.getByRole('button', { name: '查看变更', exact: true }).click()
    await page.locator('.fact-provenance-popover:visible .change-history').getByText(/人工维护/).waitFor()
    await page.screenshot({ path: path.join(root, '.cache/automatic-admission.png'), animations: 'disabled' })
    await api('/cognition/facts/memory/' + fact.id, 'DELETE')
    assert.equal((await completed((await api('/cognition/extractions', 'POST', value)).id)).summary.blocked, 1)
    assert.equal((await api('/cognition/memories?area=facts')).total, 0)
    assert.equal(embeddingCalls, 0)
    assert.deepEqual(errors, [])
    console.log('Automatic admission smoke passed: default automatic memory and graph, per-reply counts, UI policy switches, explicit bulk approval, editable history, correction/deletion protection, zero Embedding requests.')
  } finally { if (application) await application.close(); server.closeAllConnections(); await new Promise(resolve => server.close(resolve)) }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
