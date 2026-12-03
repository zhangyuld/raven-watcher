/** Reversible conversation pinning preserves selection, drafts and persisted ordering. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `conversation-pins-${Date.now()}`)
let application, page
const errors = []
const server = createServer((_request, response) => { response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ data: [{ id: 'pin-model' }] })) })
/** Start the same persisted profile across separate desktop launches. */
async function launch() {
  application = await electron.launch({ executablePath: require('electron'), args: ['.', `--user-data-dir=${profile}`, '--test-hidden'], cwd: root, timeout: 45000 })
  page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page); page.setDefaultTimeout(15000)
  page.on('pageerror', error => errors.push(error.message))
  await page.locator('.composer textarea').waitFor()
}
/** Use the authenticated local application boundary. */
async function api(route, method = 'GET', body) {
  return page.evaluate(async ({ route, method, body }) => {
    const runtime = await window.desktop.getRuntime()
    const response = await fetch(runtime.baseUrl + route, { method, headers: { Authorization: `Bearer ${runtime.token}`, 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })
    if (!response.ok) throw new Error(await response.text())
    return response.json()
  }, { route, method, body })
}
/** Open a menu for another row without selecting that conversation. */
async function menu(title) { await page.locator('.conversation-row .item').filter({ hasText: title }).click({ button: 'right' }); await page.getByRole('menu', { name: '对话操作', exact: true }).waitFor() }
async function main() {
  await fs.mkdir(profile, { recursive: true })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    await launch()
    await page.evaluate(port => window.desktop.saveConnection({ connection: { id: 'default', name: '置顶测试', base_url: `http://127.0.0.1:${port}/v1`, model: 'pin-model', timeout: 30 }, apiKey: 'pin-key' }), server.address().port)
    const old = await api('/conversations', 'POST', { title: '旧对话' })
    const middle = await api('/conversations', 'POST', { title: '中间对话' })
    const recent = await api('/conversations', 'POST', { title: '最新对话' })
    await page.reload()
    await page.locator('.conversation-row.active .item[title="最新对话"]').waitFor()
    await page.locator('.composer textarea').fill('当前草稿不会被置顶操作清空')
    await menu('旧对话')
    assert.equal(await page.getByRole('menuitem', { name: /隐藏|私密/ }).count(), 0)
    await page.getByRole('menuitem', { name: '置顶', exact: true }).click()
    await page.waitForFunction(() => document.querySelector('.conversation-row .item')?.getAttribute('title') === '旧对话')
    assert.equal(await page.locator('.conversation-row.active .item').getAttribute('title'), '最新对话')
    assert.equal(await page.locator('.composer textarea').inputValue(), '当前草稿不会被置顶操作清空')
    await page.locator('.conversation-row .item[title="旧对话"] .pin-marker').waitFor()
    await menu('中间对话'); await page.getByRole('menuitem', { name: '置顶', exact: true }).click()
    await page.waitForFunction(() => document.querySelector('.conversation-row .item')?.getAttribute('title') === '中间对话')
    assert.deepEqual((await api('/conversations')).map(item => item.id), [middle.id, old.id, recent.id])
    assert.equal((await api('/conversations')).find(item => item.id === old.id).updated_at, old.updated_at)
    await menu('旧对话'); await page.getByRole('menuitem', { name: '取消置顶', exact: true }).click()
    await page.waitForFunction(() => document.querySelectorAll('.pin-marker').length === 1)
    assert.deepEqual((await api('/conversations')).map(item => item.id), [middle.id, recent.id, old.id])
    await menu('中间对话'); await page.getByRole('menuitem', { name: '重命名', exact: true }).click()
    await page.locator('.el-message-box input').fill('置顶保留的名称')
    await page.locator('.el-message-box').getByRole('button', { name: '保存', exact: true }).click()
    await page.locator('.conversation-row .item[title="置顶保留的名称"] .pin-marker').waitFor()
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await page.getByRole('link', { name: '← 返回对话', exact: true }).click()
    await page.locator('.conversation-row .item[title="置顶保留的名称"] .pin-marker').waitFor()
    await application.close(); application = null; await launch()
    await page.locator('.conversation-row .item[title="置顶保留的名称"] .pin-marker').waitFor()
    assert.equal(await page.locator('.conversation-row .item').first().getAttribute('title'), '置顶保留的名称')
    await page.locator('.conversation-row .item[title="最新对话"]').click()
    await page.waitForFunction(() => document.querySelector('.composer textarea')?.value === '当前草稿不会被置顶操作清空')
    await page.screenshot({ path: path.join(root, '.cache/conversation-pins.png'), animations: 'disabled' })
    await menu('置顶保留的名称'); await page.getByRole('menuitem', { name: '删除', exact: true }).click()
    await page.locator('.el-message-box').getByRole('button', { name: '删除', exact: true }).click()
    await page.locator('.conversation-row .item[title="置顶保留的名称"]').waitFor({ state: 'detached' })
    assert.deepEqual(errors, [])
    console.log('Conversation pin smoke passed: context pin/unpin, grouped recency ordering, no selection/draft changes, rename preservation, route/restart persistence and deletion; private actions absent.')
  } finally { if (application) await application.close(); server.closeAllConnections(); await new Promise(resolve => server.close(resolve)) }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
