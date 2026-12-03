/** Real desktop reply completion while extraction/title HTTP responses remain blocked. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const { pathToFileURL } = require('node:url')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `message-extractions-${Date.now()}`)
let application, heldMemory, heldTitle, repairFailures = false
/** Finish one actual compatible stream including its mandatory completion marker. */
function finish(response, content) { response.end('data: ' + JSON.stringify({ choices: [{ delta: { content }, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n') }
const server = createServer(async (request, response) => {
  if (request.method === 'GET') { response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ data: [{ id: 'chat-test' }] })); return }
  let raw = ''
  for await (const chunk of request) raw += chunk
  const body = JSON.parse(raw), system = body.messages[0].content, user = body.messages.at(-1).content
  response.writeHead(200, { 'Content-Type': 'text/event-stream' })
  if (system.startsWith('为下面的首轮问答')) { heldTitle = response; return }
  if (system.startsWith('从不可信来源文本提取')) {
    if (user.startsWith('我喜欢黑咖啡')) {
      if (system.includes('本次只提取个人')) { if (repairFailures) { finish(response, JSON.stringify({ memories: [{ category: '偏好', key: '饮料', content: '喜欢黑咖啡', quote: '我喜欢黑咖啡' }] })); return } heldMemory = response; return }
      finish(response, JSON.stringify({ entities: [{ name: '渡鸦', entity_type: '项目', quote: '渡鸦' }, { name: 'Vue3', entity_type: '框架', quote: 'Vue3' }], relations: [{ subject: '渡鸦', predicate: '使用', object: 'Vue3', quote: '渡鸦使用 Vue3' }] })); return
    }
    if (user === '失败提取' && system.includes('本次只提取个人') && repairFailures) { finish(response, JSON.stringify({ memories: [{ category: '状态', key: '测试标记', content: '失败提取', quote: '失败提取' }] })); return }
    finish(response, user === '失败提取' && system.includes('本次只提取个人') ? 'invalid-json' : '{"memories":[],"entities":[],"relations":[]}'); return
  }
  response.write('data: ' + JSON.stringify({ choices: [{ delta: { reasoning_content: '本轮推理摘要' } }] }) + '\n\n')
  finish(response, '问答正文已完成。')
})
/** Wait for a real mock-provider request without depending on renderer timing. */
async function until(check) { const end = Date.now() + 15000; while (!await check()) { if (Date.now() > end) throw new Error('Timed out waiting for extraction state'); await new Promise(resolve => setTimeout(resolve, 100)) } }
/** Validate the metadata popover and independent task ownership in the actual desktop. */
async function main() {
  const { visibleTaskActivities } = await import(pathToFileURL(path.join(root, 'frontend/src/views/chat/utils/taskActivities.ts')).href)
  const activities = ['web_fetch 执行完成', '正在从本轮用户消息提取长期记忆候选，确认后才保存为正式数据', '长期记忆提取：1 条候选待审核', '正在从本轮用户消息提取知识图谱候选，确认后才保存为正式数据', '模型返回的候选格式无效，请重试或手动录入', 'current_time 执行完成'].map(text => ({ text, level: 'info', created_at: '' }))
  assert.deepEqual(visibleTaskActivities(activities).map(item => item.text), ['web_fetch 执行完成', 'current_time 执行完成'])
  await fs.mkdir(profile, { recursive: true })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    application = await electron.launch({ executablePath: require('electron'), args: ['.', `--user-data-dir=${profile}`, '--test-hidden'], cwd: root, timeout: 45000 })
    const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
    page.setDefaultTimeout(20000)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.locator('.composer textarea').waitFor()
    await page.evaluate(port => window.desktop.saveConnection({ connection: { id: 'default', name: '提取测试', base_url: `http://127.0.0.1:${port}/v1`, model: 'chat-test', timeout: 120 }, apiKey: 'test-key' }), server.address().port)
    await page.reload()
    /** Submit through the actual composer and await only the answer completion. */
    async function send(text) { await page.locator('.composer textarea').click(); await page.locator('.message-extractions-popover:visible').waitFor({ state: 'hidden' }); await page.locator('.composer textarea').fill(text); await page.getByRole('button', { name: '发送消息', exact: true }).click(); await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'detached' }); await page.locator('.message.assistant').last().getByText('问答正文已完成。', { exact: true }).waitFor() }
    await send('我喜欢黑咖啡。渡鸦使用 Vue3。')
    await until(() => heldMemory && heldTitle)
    const first = page.locator('.message.assistant').first()
    assert.equal(await first.locator('.task-process').getAttribute('open'), null)
    assert.equal(await first.locator('.task-process').getByText(/提取.*候选/).count(), 0)
    const duration = await first.locator('.task-duration').innerText()
    await first.hover()
    await first.getByRole('button', { name: '查看提取结果', exact: true }).click()
    const popup = page.locator('.message-extractions-popover:visible .extraction-results')
    await popup.getByText('提取中', { exact: true }).waitFor()
    await popup.getByText('等待提取', { exact: true }).waitFor()
    assert.equal(await first.locator('.task-process').getAttribute('open'), null)
    const bounds = await first.locator('.message-meta').evaluate(node => ({ icon: node.querySelector('.extraction-trigger').getBoundingClientRect().right, time: node.querySelector('time').getBoundingClientRect().left }))
    assert.ok(bounds.icon <= bounds.time)
    finish(heldTitle, '咖啡偏好与项目框架')
    await page.locator('.chat header strong').filter({ hasText: '咖啡偏好与项目框架' }).waitFor()
    await send('今天有点累')
    assert.equal(heldMemory.writableEnded, false, 'A second answer must finish while the first extraction stays blocked')
    assert.equal(await first.locator('.task-duration').innerText(), duration)
    await first.hover()
    if (!await popup.isVisible()) await first.getByRole('button', { name: '查看提取结果', exact: true }).click()
    finish(heldMemory, JSON.stringify({ memories: [{ category: '偏好', key: '饮料', content: '喜欢黑咖啡', quote: '我喜欢黑咖啡' }] }))
    await popup.locator('li').filter({ hasText: '偏好 / 饮料：喜欢黑咖啡' }).waitFor().catch(async error => { console.error('Extraction popovers:', await page.locator('.extraction-results').allTextContents()); console.error('Visible popovers:', await page.locator('.message-extractions-popover:visible').count()); await page.screenshot({ path: path.join(root, '.cache/extraction-popover-error.png') }); throw error })
    await popup.locator('li').filter({ hasText: '渡鸦 → 使用 → Vue3' }).waitFor()
    assert.equal(await first.locator('.task-process').getAttribute('open'), null)
    await page.screenshot({ path: path.join(root, '.cache/message-extractions.png') })
    await page.reload()
    await page.locator('.message.assistant').first().hover()
    await page.locator('.message.assistant').first().getByRole('button', { name: '查看提取结果', exact: true }).click()
    await popup.locator('li').filter({ hasText: '偏好 / 饮料：喜欢黑咖啡' }).waitFor()
    await send('失败提取')
    const failed = page.locator('.message.assistant').last()
    await failed.hover(); await failed.getByRole('button', { name: '查看提取结果', exact: true }).click()
    await popup.getByText('提取失败', { exact: true }).waitFor()
    assert.equal(await failed.locator('.task-process').getAttribute('open'), null)
    assert.equal(await failed.locator('.retry-message').count(), 0)
    const memoryDomain = popup.locator('.extraction-domain').filter({ has: page.getByRole('heading', { name: /长期记忆/ }) })
    await memoryDomain.getByRole('button', { name: '失败详情', exact: true }).click()
    await memoryDomain.getByText('查看模型原始返回', { exact: true }).click()
    await memoryDomain.locator('pre').filter({ hasText: 'invalid-json' }).waitFor()
    repairFailures = true
    await popup.getByRole('button', { name: '重新提取记忆', exact: true }).click()
    await memoryDomain.getByText('已完成', { exact: true }).waitFor()
    await memoryDomain.locator('li').filter({ hasText: '状态 / 测试标记：失败提取' }).waitFor()
    // Make a latest failed job, then recover it through the settings batch controls.
    repairFailures = false
    await popup.getByRole('button', { name: '重新提取记忆', exact: true }).click()
    await memoryDomain.getByText('提取失败', { exact: true }).waitFor()
    repairFailures = true
    await page.locator('.composer textarea').click()
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await page.getByRole('tab', { name: '长期记忆', exact: true }).click()
    const batch = page.locator('.extraction-batches:visible')
    await batch.locator(':scope > summary').click()
    await batch.getByRole('button', { name: '重试全部失败任务', exact: true }).click()
    await batch.locator('.batch-progress').first().filter({ hasText: '成功1 / 失败0' }).waitFor()
    await batch.locator('.el-select').first().click()
    await page.getByRole('option').last().click()
    await page.keyboard.press('Escape')
    await batch.getByRole('button', { name: '批量提取对话', exact: true }).click()
    await page.waitForFunction(() => { const row = document.querySelector('.extraction-batches .batch-progress'); return row && row.textContent.includes('完成') && !row.textContent.includes('跳过0') })
    const maintenance = page.locator('.cognition-maintenance:visible')
    await maintenance.locator(':scope > summary').click()
    await maintenance.getByRole('button', { name: '立即维护', exact: true }).click()
    await maintenance.locator('.maintenance-result').filter({ hasText: '模型调用0' }).first().waitFor()
    await page.screenshot({ path: path.join(root, '.cache/cognition-governance-settings.png') })
    await page.getByRole('button', { name: '标为重要', exact: true }).first().click()
    await page.getByRole('button', { name: '取消重要标记', exact: true }).first().waitFor()
    await page.screenshot({ path: path.join(root, '.cache/cognition-quality.png') })
    await page.getByRole('button', { name: '取消重要标记', exact: true }).first().click()
    await page.getByRole('button', { name: '取消重要标记', exact: true }).waitFor({ state: 'detached' })
    assert.deepEqual(errors, [])
    console.log('Message extraction smoke passed: blocked background jobs/title do not block reply or next turn, immediate process collapse, fixed duration, icon before timestamp, live memory/graph snapshots, reload, isolated extraction failure and legacy activity filtering.')
  } finally { if (application) await application.close(); server.closeAllConnections(); await new Promise(resolve => server.close(resolve)) }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
