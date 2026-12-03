/** Real Electron coverage for scoped recall, consent, portable export and restore preview. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `persona-memory-${Date.now()}`)
const downloaded = path.join(profile, 'exported-memory.zip')
const requests = []
let application
const server = createServer(async (request, response) => {
  if (request.method === 'GET') { response.end(JSON.stringify({ data: [{ id: 'memory-chat' }] })); return }
  let raw = ''; for await (const chunk of request) raw += chunk
  const body = JSON.parse(raw), system = body.messages[0].content
  let text
  if (system.startsWith('从不可信来源文本提取')) {
    const source = body.messages.at(-1).content
    text = JSON.stringify({ memories: source.includes('我喜欢黑咖啡') ? [{ category: '偏好', key: '饮料', content: '用户喜欢黑咖啡', expires_at: '', quote: '我喜欢黑咖啡' }] : [], entities: [], relations: [] })
  } else if (system.startsWith('为下面的首轮问答')) text = '记忆验证'
  else { requests.push(body); text = system.includes('用户喜欢黑咖啡') ? '我记得你喜欢黑咖啡。' : '本轮没有读取跨会话记忆。' }
  response.writeHead(200, { 'Content-Type': 'text/event-stream' })
  response.end('data: ' + JSON.stringify({ choices: [{ delta: { content: text }, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n')
})

/** Exercise only the authenticated application endpoints for fixture assertions. */
async function api(page, route, method = 'GET', value) {
  return page.evaluate(async ({ route, method, value }) => {
    const runtime = await window.desktop.getRuntime()
    const response = await fetch(runtime.baseUrl + route, { method, headers: { Authorization: `Bearer ${runtime.token}`, 'Content-Type': 'application/json' }, body: value === undefined ? undefined : JSON.stringify(value) })
    const data = await response.json(); if (!response.ok) throw new Error(JSON.stringify(data)); return data
  }, { route, method, value })
}

/** Wait for real extraction completion rather than fixed timing delays. */
async function waitMemories(page, count) {
  await page.waitForFunction(async count => {
    const runtime = await window.desktop.getRuntime()
    const result = await fetch(runtime.baseUrl + '/cognition/memories', { headers: { Authorization: `Bearer ${runtime.token}` } }).then(r => r.json())
    return result.total === count
  }, count, { timeout: 30000 })
}

/** Verify UI persistence and archives in a disposable desktop profile. */
async function main() {
  await fs.mkdir(profile, { recursive: true }); await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    application = await electron.launch({ executablePath: require('electron'), args: ['.', `--user-data-dir=${profile}`, '--test-hidden'], cwd: root, timeout: 45000 })
    const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page), errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.locator('.composer textarea').waitFor()
    await page.evaluate(async port => window.desktop.saveConnection({ connection: { id: 'default', name: '测试连接', base_url: `http://127.0.0.1:${port}/v1`, model: 'memory-chat', timeout: 30 }, apiKey: 'memory-test-secret' }), server.address().port)
    await api(page, '/personas', 'PUT', { personas: [{ id: 'a', name: '甲', assistant_name: '甲' }, { id: 'b', name: '乙', assistant_name: '乙' }], default_persona_id: 'a' })
    await api(page, '/cognition/settings', 'PUT', { memory_enabled: true, graph_enabled: true, automatic_memory: true, automatic_graph: false, auto_save_memory: true, auto_save_graph: true })
    await api(page, '/cognition/memories', 'POST', { persona_id: 'b', category: '偏好', key: '饮料', content: '乙专属秘密果汁' })
    if (process.argv.includes('--backup-only')) {
      await api(page, '/cognition/memories', 'POST', { persona_id: 'a', category: '偏好', key: '饮料', content: '用户喜欢黑咖啡' })
      await page.reload(); await page.locator('.composer textarea').waitFor(); await page.waitForFunction(() => !document.querySelector('.composer textarea')?.disabled)
    } else {
    await page.reload(); await page.locator('.composer textarea').waitFor(); await page.waitForFunction(() => !document.querySelector('.composer textarea')?.disabled)
    await page.locator('.composer textarea').fill('首次未发送的草稿')
    await page.locator('.memory-switch').click()
    await page.waitForFunction(() => !document.querySelector('.memory-switch')?.classList.contains('is-checked') && document.querySelectorAll('.conversation-row').length > 0)
    assert.equal((await api(page, '/conversations'))[0].memory_enabled,0)
    await page.reload(); await page.locator('.composer textarea').waitFor(); await page.waitForFunction(() => !document.querySelector('.composer textarea')?.disabled)
    assert.ok(!await page.locator('.memory-switch').evaluate(node => node.classList.contains('is-checked')))
    assert.equal(await page.locator('.composer textarea').inputValue(),'首次未发送的草稿')
    await page.getByRole('button',{name:'＋ 新建对话',exact:true}).click()
    /** Send and settle the exact user turn displayed in the current window. */
    const send = async text => {
      await page.locator('.composer textarea').fill(text)
      await page.getByRole('button', { name: '发送消息', exact: true }).click()
      await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'detached', timeout: 30000 })
      await page.locator('.message.assistant').last().waitFor()
      await page.waitForFunction(() => !document.querySelector('.composer textarea')?.disabled)
    }
    await send('我喜欢黑咖啡')
    await waitMemories(page, 2)
    const original = (await api(page, '/conversations'))[0]
    await page.getByRole('button', { name: '＋ 新建对话', exact: true }).click()
    await send('你还记得我的饮料偏好吗？')
    assert.match(await page.locator('.message.assistant').last().innerText(), /我记得你喜欢黑咖啡/)
    assert.ok(!JSON.stringify(requests.at(-1).messages).includes('乙专属秘密果汁'))
    const second = (await api(page, '/conversations')).find(c => c.id !== original.id)
    await page.locator('.memory-switch').click()
    await page.waitForFunction(() => !document.querySelector('.memory-switch')?.classList.contains('is-checked'))
    await send('这次不要使用跨会话记忆')
    assert.ok(!JSON.stringify(requests.at(-1).messages[0]).includes('用户喜欢黑咖啡'))
    assert.match(await page.locator('.message.assistant').last().innerText(), /没有读取跨会话记忆/)
    await page.reload(); await page.locator('.composer textarea').waitFor(); await page.waitForFunction(() => !document.querySelector('.composer textarea')?.disabled)
    assert.equal((await api(page, '/conversations')).find(c => c.id === second.id).memory_enabled, 0)
    }
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await page.getByRole('tab', { name: '长期记忆', exact: true }).click()
    const maintenance = page.locator('.memory-maintenance')
    await maintenance.locator('.memory-backup-details > summary').click()
    await maintenance.getByText(/全文检索可用/).waitFor()
    assert.match(await maintenance.locator('.memory-path').innerText(), /memory$/)
    const budget = maintenance.locator('input[role="spinbutton"]')
    await budget.fill('700'); await maintenance.getByRole('button', { name: '保存预算', exact: true }).click()
    await maintenance.getByText('记忆预算已保存', { exact: true }).waitFor()
    assert.equal((await api(page, '/memory/status')).settings.token_budget, 700)
    await page.locator('.memory-owner-filter .el-select__caret').click()
    await page.getByRole('option', { name: '甲', exact: true }).click()
    await page.waitForFunction(() => document.querySelectorAll('.cognition-workspace article').length === 1)
    await page.locator('.cognition-workspace article').filter({ hasText: '黑咖啡' }).waitFor()
    assert.equal(await page.locator('.cognition-workspace article').filter({ hasText: '乙专属秘密果汁' }).count(), 0)
    await application.evaluate(({ session }, target) => {
      globalThis.memoryDownloadState = 'waiting'
      session.defaultSession.on('will-download', (_event, item) => { item.setSavePath(target); item.once('done', (_event, state) => { globalThis.memoryDownloadState = state }) })
    }, downloaded)
    await maintenance.getByRole('button', { name: '导出记忆', exact: true }).click()
    for (let i=0;i<100 && await application.evaluate(() => globalThis.memoryDownloadState) !== 'completed';i++) await new Promise(resolve => setTimeout(resolve,50))
    assert.equal(await application.evaluate(() => globalThis.memoryDownloadState),'completed')
    assert.ok((await fs.stat(downloaded)).size > 100)
    await maintenance.locator('input[type="file"]').setInputFiles(downloaded)
    const dialog = page.getByRole('dialog', { name: '恢复记忆预览' })
    await dialog.waitFor(); assert.match(await dialog.innerText(), /共 2 条/)
    const ownerA = dialog.locator('.el-form-item').filter({ hasText: '甲' }).first()
    await ownerA.locator('.el-select__caret').click()
    await page.getByRole('option', { name: '乙', exact: true }).click()
    await dialog.getByRole('button', { name: '备份并恢复', exact: true }).click()
    await dialog.waitFor({ state: 'hidden' })
    await maintenance.getByText(/恢复完成/).waitFor()
    const memories = (await api(page, '/cognition/memories')).items
    assert.ok(memories.some(m => m.persona_id === 'b' && m.content === '用户喜欢黑咖啡'))
    assert.ok((await api(page, '/memory/status')).records >= 3)
    await maintenance.scrollIntoViewIfNeeded()
    await page.screenshot({ path: path.join(root, '.cache', 'persona-memory-settings.png') })
    assert.deepEqual(errors, [])
    console.log(process.argv.includes('--backup-only') ? 'Memory backup passed: initially folded panel, budget save, owner filters, real download and mapped restore.' : 'Persona memory desktop: automatic extraction, cross-window recall, persona isolation, per-chat consent/reload, budget, filters, real download and mapped restore passed')
  } finally {
    await application?.evaluate(({ app }) => app.exit(0)).catch(() => {})
    await application?.close().catch(() => {})
    await new Promise(resolve => server.close(resolve))
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
