/** Exercise knowledge settings, actual embedding HTTP, file upload, LangGraph retrieval and cited preview. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `knowledge-smoke-${Date.now()}`)
let application, embeddingCalls = 0, retrievedTurns = 0, catalogRequests = 0, catalogMode = 'success'
const server = createServer(async (request, response) => {
  if (request.url === '/v1/models') {
    catalogRequests++
    assert.equal(request.headers.authorization, 'Bearer knowledge-test-key')
    response.setHeader('Content-Type', 'application/json')
    if (catalogMode === 'failure') { response.writeHead(503); response.end(JSON.stringify({ error: { message: 'test-only-unavailable' } })); return }
    response.end(JSON.stringify({ data: catalogMode === 'empty' ? [] : [{ id: 'embed-3' }, { id: 'chat-test' }, { id: 'embed-3' }, { id: 'vendor/deepseek-embed' }] }))
    return
  }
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
  if (request.url === '/v1/embeddings') {
    embeddingCalls++
    response.setHeader('Content-Type', 'application/json')
    response.end(JSON.stringify({ data: body.input.map((_text, index) => ({ index, embedding: [1, 0, 0] })) }))
    return
  }
  response.setHeader('Content-Type', 'text/event-stream')
  const hasKnowledge = body.tools?.some(item => item.function.name === 'knowledge_search')
  const observed = body.messages.at(-1).role === 'tool'
  const evidence = observed ? JSON.parse(body.messages.at(-1).content).results.find(item => item.text.includes('Vue3')) : null
  const delta = hasKnowledge && !observed ? { tool_calls: [{ index: 0, id: 'knowledge-call', type: 'function', function: { name: 'knowledge_search', arguments: '{"query":"渡鸦使用什么框架"}' } }] } : { content: observed ? `渡鸦使用 **Vue3** 与 LangGraph [${evidence.citation.label}]。未观测编号 [K999] 保持文本。` : '本轮未使用知识库。' }
  if (observed) { assert.match(body.messages.at(-1).content, /Vue3/); retrievedTurns++ }
  response.end('data: ' + JSON.stringify({ choices: [{ delta, finish_reason: delta.tool_calls ? 'tool_calls' : 'stop' }] }) + '\n\ndata: [DONE]\n\n')
})

/** Make only authenticated requests to the current app's owned local backend. */
async function api(route, method = 'GET', body) {
  return application.firstWindow().then(page => page.evaluate(async ({ route, method, body }) => {
    const runtime = await window.desktop.getRuntime()
    const response = await fetch(runtime.baseUrl + route, { method, headers: { Authorization: `Bearer ${runtime.token}`, 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })
    if (!response.ok) throw new Error(await response.text())
    return response.json()
  }, { route, method, body }))
}

/** Verify the actual UI and provider boundary using an isolated desktop data directory. */
async function main() {
  await fs.mkdir(profile, { recursive: true })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    application = await electron.launch({ executablePath: process.env.AGENT_PACKAGED_APP || require('electron'), args: [...(process.env.AGENT_PACKAGED_APP ? [] : ['.']), `--user-data-dir=${profile}`, '--test-hidden'], cwd: root, timeout: 45000 })
    const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
    page.setDefaultTimeout(20000)
    page.on('pageerror', error => console.error('Knowledge renderer:', error.message))
    await page.locator('.composer textarea').waitFor()
    await page.evaluate(async port => { await window.desktop.saveConnection({ connection: { id: 'default', name: '知识库测试连接', base_url: `http://127.0.0.1:${port}/v1`, model: 'chat-test', timeout: 120 }, apiKey: 'knowledge-test-key' }) }, server.address().port)
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await page.getByRole('tab', { name: '知识库', exact: true }).click()
    const embedding = page.locator('.embedding-form')
    await embedding.locator('.el-select').first().click()
    await page.getByRole('option', { name: '知识库测试连接', exact: true }).click()
    const savedBeforeCatalog = await api('/settings')
    const embeddingBeforeCatalog = await api('/knowledge/embedding')
    await embedding.getByRole('button', { name: '获取模型', exact: true }).click()
    await page.locator('.knowledge-workspace .result').filter({ hasText: '已获取 3 个模型' }).waitFor({ timeout: 8000 }).catch(async error => { console.error(await page.locator('.knowledge-workspace').innerText()); throw error })
    assert.equal(catalogRequests, 1, 'The real knowledge button must reach GET /models through IPC')
    assert.deepEqual(await api('/settings'), savedBeforeCatalog, 'Catalog discovery must not change connection settings or activation')
    assert.deepEqual(await api('/knowledge/embedding'), embeddingBeforeCatalog, 'Catalog discovery must not save the embedding draft')
    await embedding.locator('.el-select').nth(1).click()
    await page.locator('.el-select-group__title:visible').first().waitFor()
    assert.deepEqual(await page.locator('.el-select-group__title:visible').allTextContents(), ['chat', 'deepseek', 'embed'])
    await page.getByRole('option', { name: 'embed-3', exact: true }).click()
    catalogMode = 'empty'
    await embedding.getByRole('button', { name: '获取模型', exact: true }).click()
    await page.locator('.knowledge-workspace .result').filter({ hasText: '服务未返回模型' }).waitFor()
    catalogMode = 'failure'
    await embedding.getByRole('button', { name: '获取模型', exact: true }).click()
    await page.locator('.knowledge-workspace .error').filter({ hasText: '也可手动输入 Embedding 模型 ID' }).waitFor()
    catalogMode = 'success'
    await embedding.locator('.el-select').nth(1).click()
    await embedding.locator('.el-select').nth(1).locator('input').fill('manual-embedding')
    await page.getByRole('option', { name: 'manual-embedding', exact: true }).click()
    assert.equal(await embedding.locator('.el-select').nth(1).innerText(), 'manual-embedding', 'Manual entry remains available after catalog failure')
    await embedding.locator('.el-select').nth(1).locator('input').fill('embed-3')
    await page.getByRole('option', { name: 'embed-3', exact: true }).click()
    await embedding.locator('.el-checkbox').click()
    await page.getByRole('button', { name: '测试连接', exact: true }).click()
    await page.getByText('Embedding 连接成功，维度 3', { exact: true }).waitFor({ timeout: 8000 }).catch(async error => { console.error(await page.locator('.knowledge-workspace').innerText()); await page.screenshot({ path: path.join(root, '.cache/knowledge-error.png') }); throw error })
    await page.getByRole('button', { name: '保存向量配置', exact: true }).click()
    await page.getByText('向量配置已保存；不兼容的资料需重建索引。').waitFor()
    await page.getByRole('button', { name: '新建知识库', exact: true }).click()
    await page.locator('.el-message-box input').fill('渡鸦工程资料')
    await page.locator('.el-message-box').getByRole('button', { name: '保存', exact: true }).click()
    await page.locator('.knowledge-workspace > .el-checkbox').click()
    const chooser = page.waitForEvent('filechooser')
    await page.getByRole('button', { name: '导入资料', exact: true }).click()
    await (await chooser).setFiles({ name: '渡鸦架构.md', mimeType: 'text/markdown', buffer: Buffer.from('# 渡鸦架构\n\n渡鸦项目使用 Vue3、Element Plus 和 LangGraph。\n\n资料中的 <script>标签</script> 必须作为原文显示。') })
    await page.locator('.document-row').getByText(/个片段 · 可检索/).waitFor({ timeout: 15000 }).catch(async error => { console.error(await page.locator('.knowledge-workspace').innerText()); throw error })
    await page.locator('.index-jobs .job').getByRole('button', { name: '移除记录', exact: true }).waitFor()
    for (const width of [960, 1280]) {
      await page.setViewportSize({ width, height: 900 })
      const row = await page.locator('.index-jobs .job').evaluate(node => {
        const summary = node.querySelector('.summary').getBoundingClientRect(), actions = node.querySelector('.job-actions').getBoundingClientRect(), box = node.getBoundingClientRect()
        return { infoRight: summary.right, actionsLeft: actions.left, actionsRight: actions.right, right: box.right, center: summary.y + summary.height / 2, actionCenter: actions.y + actions.height / 2, width: node.clientWidth, scroll: node.scrollWidth }
      })
      assert.ok(row.infoRight <= row.actionsLeft && Math.abs(row.center - row.actionCenter) < 2 && row.actionsRight <= row.right + 1 && row.scroll <= row.width + 1, JSON.stringify(row))
    }
    await page.locator('.index-jobs').scrollIntoViewIfNeeded()
    await page.screenshot({ path: path.join(root, '.cache/index-job-row.png') })
    await page.locator('.index-jobs .job').getByRole('button', { name: '移除记录', exact: true }).click()
    await page.locator('.index-jobs .job').waitFor({ state: 'detached' })
    await page.reload()
    await page.getByRole('tab', { name: '知识库', exact: true }).click()
    await page.locator('.knowledge-workspace .library-controls .el-select').click()
    await page.getByRole('option', { name: '渡鸦工程资料', exact: true }).click()
    await page.locator('.document-row').getByText(/个片段 · 可检索/).waitFor()
    assert.equal(await page.locator('.index-jobs .job').count(), 0)
    await page.locator('.document-row').getByRole('button', { name: '原文', exact: true }).click()
    await page.locator('.source-section pre').filter({ hasText: 'Vue3' }).waitFor()
    assert.equal(await page.locator('.source-section script').count(), 0)
    await page.screenshot({ path: path.join(root, '.cache/knowledge-preview.png') })
    await page.getByRole('button', { name: 'Close this dialog', exact: true }).click()
    await page.getByRole('dialog').waitFor({ state: 'hidden' })
    await page.locator('.settings-tabs > .el-tabs__content').evaluate(node => { node.scrollTop = 0 })
    await page.screenshot({ path: path.join(root, '.cache/knowledge-settings.png') })
    await page.evaluate(() => { location.hash = '#/' })
    const input = page.locator('.composer textarea')
    await input.fill('渡鸦使用什么框架？')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    const assistant = page.locator('.message.assistant').last()
    await assistant.locator('button.knowledge-citation').waitFor()
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'detached' })
    assert.equal(await assistant.locator('button.knowledge-citation').count(), 1, 'Only observed labels become clickable')
    await assistant.locator('button.knowledge-citation').click()
    await page.locator('.source-section pre').filter({ hasText: 'Vue3' }).waitFor()
    await page.getByRole('button', { name: 'Close this dialog', exact: true }).click()
    await page.getByRole('dialog').waitFor({ state: 'hidden' })
    await assistant.getByRole('button', { name: /参考来源 \d+/ }).click()
    const evidencePopover = page.locator('.message-references-popover:visible')
    const citedLabel = await assistant.locator('button.knowledge-citation').innerText()
    await evidencePopover.getByRole('button', { name: new RegExp(citedLabel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')) }).click()
    await page.locator('.source-section pre').filter({ hasText: 'Vue3' }).waitFor()
    await page.getByRole('button', { name: 'Close this dialog', exact: true }).click()
    await page.getByRole('dialog').waitFor({ state: 'hidden' })
    assert.equal(retrievedTurns, 1)
    await page.reload()
    await page.locator('.message.assistant button.knowledge-citation').waitFor()
    await page.locator('.capability-trigger').click()
    await page.getByRole('option').filter({ hasText: '本轮不使用知识库' }).click()
    await input.fill('这次不查询资料')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('本轮未使用知识库。', { exact: true }).waitFor()
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'detached' })
    assert.equal(retrievedTurns, 1)
    const libraries = await api('/knowledge/libraries')
    const documents = await api(`/knowledge/libraries/${libraries.find(item => item.name === '渡鸦工程资料').id}/documents`)
    await api(`/knowledge/documents/${documents[0].id}`, 'DELETE')
    await page.locator('.message.assistant button.knowledge-citation').first().click()
    await page.getByText('来源已删除或尚未成功入库，当前引用不可用。', { exact: true }).waitFor()
    await page.getByRole('button', { name: 'Close this dialog', exact: true }).click()
    await page.getByRole('dialog').waitFor({ state: 'hidden' })
    await page.screenshot({ path: path.join(root, '.cache/knowledge-chat.png') })
    assert.ok(embeddingCalls >= 4)
    console.log('Knowledge desktop smoke passed: real model-fetch button with reactive saved profile, authenticated grouped catalog, empty/failure feedback and manual fallback, unchanged settings, consented configuration, embeddings, import, scope, graph, citations, history and deleted evidence.')
  } finally { if (application) await application.close(); await new Promise(resolve => server.close(resolve)) }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
