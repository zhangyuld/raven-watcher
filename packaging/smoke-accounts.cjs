/** Real Electron and independent phone cookies exercise enrollment, ownership and concurrent account routing. */
const { _electron: electron, chromium } = require('playwright')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const { spawnSync } = require('node:child_process')
const { DatabaseSync } = require('node:sqlite')
const root = path.resolve(__dirname, '..')
let application, browser
/** Request only the currently selected account's private API through the real native transport. */
async function api(page, route, body, method) {
  return page.evaluate(async ({ route, body, method }) => {
    const r = await window.desktop.getRuntime()
    const response = await fetch(r.baseUrl + route, { method: method || (body ? 'POST' : 'GET'), headers: { Authorization: 'Bearer ' + r.token, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined })
    return { status: response.status, body: await response.json() }
  }, { route, body, method })
}
/** Authenticate a browser using username/password, then issue CSRF-protected business calls. */
async function phoneLogin(page, base, username, password) {
  await page.goto(base)
  await page.getByRole('textbox', { name: '用户名', exact: true }).fill(username)
  await page.locator('input[aria-label="账户密码"]').fill(password)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.locator('.application').waitFor()
}
/** Browser requests stay bound to their own cookie even while desktop selection changes. */
async function phoneApi(page, route, body, method) {
  return page.evaluate(async ({ route, body, method }) => {
    const state = await (await fetch('/remote/session')).json()
    const response = await fetch(route, { method: method || (body ? 'POST' : 'GET'), headers: { 'Content-Type': 'application/json', 'X-Raven-CSRF': state.csrf }, body: body ? JSON.stringify(body) : undefined })
    return { status: response.status, body: await response.json() }
  }, { route, body, method })
}
/** Use only a fresh test directory and mock online model; no installed user data is read. */
async function main() {
  const directory = await fs.mkdtemp(path.join(root, '.cache/accounts-smoke-'))
  const probe = createServer(); await new Promise(resolve => probe.listen(0, '127.0.0.1', resolve)); const port = probe.address().port; await new Promise(resolve => probe.close(resolve))
  const mock = createServer(async (req, res) => {
    if (req.method === 'GET') { res.end(JSON.stringify({ data: [{ id: 'mock' }] })); return }
    let raw = ''; for await (const part of req) raw += part
    const value = JSON.parse(raw), text = value.messages.at(-1).content
    const content = value.messages[0].content.startsWith('从不可信来源文本提取') ? '{"memories":[],"entities":[],"relations":[]}' : value.messages[0].content.startsWith('为下面的首轮问答') ? '' : '当前账户回复：' + text
    res.writeHead(200, { 'Content-Type': 'text/event-stream' })
    res.write('data: ' + JSON.stringify({ choices: [{ delta: { content } }] }) + '\n\n')
    setTimeout(() => res.end('data: ' + JSON.stringify({ choices: [{ delta: {}, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n'), 600)
  })
  await new Promise(resolve => mock.listen(0, '127.0.0.1', resolve))
  const seeded = spawnSync(path.join(root, '.venv/Scripts/python.exe'), ['-c', 'from app.infrastructure.storage import Storage; from pathlib import Path; import sys; s=Storage(Path(sys.argv[1])); s.create_conversation("existing-owner-history"); s.db.close()', directory], { cwd: path.join(root, 'backend'), windowsHide: true })
  assert.equal(seeded.status, 0, String(seeded.stderr))
  await fs.mkdir(path.join(directory, 'knowledge/user/nested'), { recursive: true })
  await fs.writeFile(path.join(directory, 'knowledge/user/nested/legacy.md'), 'existing knowledge document')
  try {
    application = await electron.launch({ executablePath: require('electron'), args: ['.', `--user-data-dir=${directory}`, '--test-hidden'], cwd: root, timeout: 60000 })
    const page = await application.firstWindow(); page.setDefaultTimeout(30000)
    await page.locator('.account-login').waitFor()
    await assert.rejects(page.evaluate(() => window.desktop.getRuntime()), /请先登录/)
    await page.getByRole('button', { name: '设置账户并进入', exact: true }).waitFor()
    assert.equal(await page.getByRole('textbox', { name: '用户名', exact: true }).inputValue(), 'ravenAdmin')
    await require('./test-account-login.cjs').ensureAccount(page)
    const backups = await fs.readdir(path.join(directory, 'account-backups'))
    assert.equal(backups.length, 1)
    const backup = new DatabaseSync(path.join(directory, 'account-backups', backups[0], 'raven-watcher.sqlite3'), { readOnly: true })
    assert.equal(backup.prepare("SELECT count(*) AS count FROM conversations WHERE title='existing-owner-history'").get().count, 1)
    backup.close()
    assert.equal(await fs.readFile(path.join(directory, 'account-backups', backups[0], 'knowledge/user/nested/legacy.md'), 'utf8'), 'existing knowledge document')
    assert.equal((await api(page, '/conversations')).body[0].title, 'existing-owner-history')
    const admin = (await page.evaluate(() => window.desktop.accountState())).account
    assert.equal(admin.username, 'ravenAdmin')
    const old = (await api(page, '/conversations', { title: '管理员私有记录' })).body
    await page.evaluate(async ({ port, model }) => {
      await window.desktop.saveConnection({ connection: { id: 'default', name: '管理员模型', base_url: model, model: 'mock' }, apiKey: 'admin-synthetic-key' })
      await window.desktop.configureRemote({ enabled: true, port })
    }, { port, model: `http://127.0.0.1:${mock.address().port}/v1` })
    await page.getByRole('button', { name: '设置', exact: true }).click()
    const editor = page.locator('.account-settings')
    assert.equal(await editor.locator('input[type=password]').count(), 0)
    assert.equal(await editor.getByRole('textbox', { name: '新账户用户名', exact: true }).count(), 0)
    await editor.getByRole('textbox', { name: '账户昵称', exact: true }).fill('Raven测试')
    await editor.getByRole('button', { name: '保存昵称', exact: true }).click()
    await editor.getByText('账户信息已保存', { exact: true }).waitFor()
    await editor.getByRole('button', { name: '修改密码', exact: true }).click()
    assert.equal(await editor.locator('input[type=password]').count(), 3)
    await editor.locator('input[aria-label="当前账户密码"]').fill('123456')
    await editor.locator('input[aria-label="新账户密码"]').fill('unused')
    await editor.getByRole('button', { name: '取消修改密码', exact: true }).click()
    assert.equal(await editor.locator('input[type=password]').count(), 0)
    await editor.getByRole('button', { name: '新增账号', exact: true }).click()
    const creation = page.getByRole('dialog', { name: '新增账号', exact: true })
    await creation.getByRole('textbox', { name: '新账户用户名', exact: true }).fill('cancelled-user')
    await creation.getByRole('button', { name: '取消新增', exact: true }).click()
    await creation.waitFor({ state: 'hidden' })
    await editor.getByRole('button', { name: '新增账号', exact: true }).click()
    await page.getByRole('textbox', { name: '新账户用户名', exact: true }).fill('phoneUser')
    await creation.getByRole('textbox', { name: '新账号昵称', exact: true }).fill('手机用户')
    await page.locator('input[aria-label="新账户初始密码"]').fill('abcdef')
    await page.locator('input[aria-label="确认初始密码"]').fill('abcdef')
    const initialPolicy = creation.getByRole('switch', { name: '新账号强制内容校验' })
    assert.equal(await initialPolicy.getAttribute('aria-checked'), 'true')
    await initialPolicy.click()
    await page.getByRole('button', { name: '创建账户', exact: true }).click()
    await page.getByText('账户已创建，可在电脑或手机登录', { exact: true }).waitFor()
    const moderation = editor.getByRole('switch', { name: '强制内容校验 phoneUser' })
    assert.equal(await moderation.getAttribute('aria-checked'), 'false')
    assert.equal(await editor.getByRole('textbox', { name: '新账户用户名', exact: true }).count(), 0)
    const discussion = await page.locator('.discussion-heading').evaluate(node => { const title=node.querySelector('h2').getBoundingClientRect(),field=node.querySelector('label').getBoundingClientRect();return {gap:field.left-title.right,center:Math.abs((field.top+field.height/2)-(title.top+title.height/2))} })
    assert.ok(discussion.gap>=10&&discussion.gap<32&&discussion.center<2,JSON.stringify(discussion))
    await page.screenshot({path:path.join(root,'.cache/account-layout-settings.png')})
    await page.getByRole('link', { name: '← 返回对话', exact: true }).click()
    assert.equal(await page.locator('.account-summary').innerText(), 'Raven测试\n切换登录')
    const row = await page.locator('.account-summary').evaluate(node=>{const name=node.querySelector('.account-nickname').getBoundingClientRect(),button=node.querySelector('button').getBoundingClientRect();return {gap:button.left-name.right,center:Math.abs(name.top+name.height/2-button.top-button.height/2)}})
    assert.ok(row.gap>=0&&row.center<2,JSON.stringify(row))
    browser = await chromium.launch({ channel: process.platform === 'win32' ? 'msedge' : undefined, headless: true })
    const adminPhone = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
    const userPhone = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
    const base = `http://127.0.0.1:${port}`
    await phoneLogin(adminPhone, base, 'ravenAdmin', '123456')
    await phoneLogin(userPhone, base, 'phoneUser', 'abcdef')
    assert.equal((await phoneApi(adminPhone, '/api/conversations')).body[0].id, old.id)
    assert.equal((await phoneApi(userPhone, '/api/conversations')).body.length, 0)
    assert.notEqual((await phoneApi(userPhone, '/api/settings')).body.connections[0].name, '管理员模型')
    assert.equal((await phoneApi(userPhone, '/remote/rpc', { command: 'credentialStatus', params: {connectionId: 'default'} })).body.has_key, false)
    assert.equal((await phoneApi(userPhone, `/api/conversations/${old.id}/messages`)).status, 404)
    const userConversation = (await phoneApi(userPhone, '/api/conversations', { title: '手机账户私有记录' })).body
    assert.equal((await phoneApi(adminPhone, `/api/conversations/${userConversation.id}/messages`)).status, 404)
    // Desktop selection changes without touching either phone's cookies or services.
    await page.evaluate(() => window.desktop.accountLogout()); await page.reload()
    await page.getByRole('textbox', { name: '用户名', exact: true }).fill('phoneUser')
    await page.locator('input[aria-label="账户密码"]').fill('abcdef')
    await page.getByRole('button', { name: '登录', exact: true }).click(); await page.locator('.application').waitFor()
    await assert.rejects(page.evaluate(() => window.desktop.accountCreate({ username: 'forbidden', password: '123456' })), /管理员/)
    const userRuntime = await page.evaluate(() => window.desktop.getRuntime())
    await page.evaluate(model => window.desktop.saveConnection({ connection: { id: 'default', name: '手机账户模型', base_url: model, model: 'mock' }, apiKey: 'user-synthetic-key' }), `http://127.0.0.1:${mock.address().port}/v1`)
    assert.equal((await api(page, '/conversations')).body[0].id, userConversation.id)
    assert.equal((await phoneApi(adminPhone, '/api/settings')).body.connections[0].name, '管理员模型')
    assert.equal((await phoneApi(userPhone, '/api/settings')).body.connections[0].name, '手机账户模型')
    const turns = await Promise.all([phoneApi(adminPhone, '/api/runs', { conversation_id: old.id, text: '管理员问题' }), phoneApi(userPhone, '/api/runs', { conversation_id: userConversation.id, text: '普通账户问题' })])
    for (const turn of turns) assert.equal(turn.status, 200, JSON.stringify(turn.body))
    assert.equal((await phoneApi(userPhone, `/api/runs/${turns[0].body.id}/poll?wait=0`)).status, 404)
    await new Promise(resolve => setTimeout(resolve, 1500))
    assert.equal((await phoneApi(adminPhone, `/api/conversations/${old.id}/messages`)).body.items.at(-1).content, '当前账户回复：管理员问题')
    assert.equal((await phoneApi(userPhone, `/api/conversations/${userConversation.id}/messages`)).body.items.at(-1).content, '当前账户回复：普通账户问题')
    assert.equal(userRuntime.baseUrl, new URL(page.url()).origin)
    await userPhone.screenshot({ path: path.join(root, '.cache/accounts-mobile.png') })
    await page.screenshot({ path: path.join(root, '.cache/accounts-desktop.png') })
    // Native login survives reload and has no time-based expiry while Electron is running.
    await page.reload()
    await page.locator('.application').waitFor()
    await application.evaluate(() => {
      globalThis.ravenTestClock = Date.now
      Date.now = () => globalThis.ravenTestClock() + 48 * 60 * 60 * 1000
    })
    try {
      assert.equal((await page.evaluate(() => window.desktop.accountState())).account.username, 'phoneUser')
      assert.ok((await page.evaluate(() => window.desktop.getRuntime())).baseUrl)
    } finally {
      await application.evaluate(() => {
        Date.now = globalThis.ravenTestClock
        delete globalThis.ravenTestClock
      })
    }
    // Only remote sessions survive a full host restart.
    await application.close(); application = null
    application = await electron.launch({ executablePath: require('electron'), args: ['.', `--user-data-dir=${directory}`, '--test-hidden'], cwd: root, timeout: 60000 })
    const restored = await application.firstWindow(); await restored.locator('.account-login').waitFor({ timeout: 60000 })
    assert.equal((await restored.evaluate(() => window.desktop.accountState())).account, null)
    await assert.rejects(restored.evaluate(() => window.desktop.getRuntime()), /请先登录/)
    assert.equal((await phoneApi(adminPhone, '/api/conversations')).body[0].id, old.id)
    assert.equal((await phoneApi(userPhone, '/api/conversations')).body[0].id, userConversation.id)
    await restored.getByRole('textbox', { name: '用户名', exact: true }).fill('phoneUser')
    await restored.locator('input[aria-label="账户密码"]').fill('abcdef')
    await restored.getByRole('button', { name: '登录', exact: true }).click()
    await restored.locator('.application').waitFor()
    await phoneApi(userPhone, '/remote/account', { name: '手机账户', currentPassword: 'abcdef', password: 'new123' })
    assert.equal((await phoneApi(userPhone, '/api/conversations')).status, 401)
    assert.equal((await phoneApi(adminPhone, '/api/conversations')).status, 200)
    await assert.rejects(restored.evaluate(() => window.desktop.getRuntime()), /请先登录/)
    await restored.reload()
    await restored.locator('.account-login').waitFor({ timeout: 30000 })
    const registry = JSON.parse(await fs.readFile(path.join(directory, 'accounts.json'), 'utf8'))
    assert.equal(registry.accounts.length, 2)
    assert.equal((await fs.readdir(path.join(directory, 'accounts'))).length, 1)
    console.log('Accounts smoke passed: native enrollment/backup, account isolation, native re-login after restart, remote session recovery and password revocation.')
  } finally {
    if (browser) await browser.close()
    if (application) await application.close()
    mock.closeAllConnections(); await new Promise(resolve => mock.close(resolve))
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
