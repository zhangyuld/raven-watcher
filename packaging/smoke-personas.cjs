/** Real desktop personality settings, per-conversation selection and immutable history. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const { DatabaseSync } = require('node:sqlite')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `personas-${Date.now()}`)
let application, liveResponse
const observed = []
const multiPersona = require('../backend/app/features.json').multi_persona_discussion
/** Emit one compatible streamed chunk. */
function delta(response, content) { response.write('data: ' + JSON.stringify({ choices: [{ delta: { content } }] }) + '\n\n') }
const server = createServer(async (request, response) => {
  if (request.method === 'GET') { response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ data: [{ id: 'chat-only' }] })); return }
  let raw = ''
  for await (const chunk of request) raw += chunk
  const body = JSON.parse(raw)
  response.writeHead(200, { 'Content-Type': 'text/event-stream' })
  const system = body.messages[0].content
  if (system.startsWith('从不可信来源文本提取')) { delta(response, '{"memories":[],"entities":[],"relations":[]}') }
  else if (system.startsWith('为下面的首轮问答')) { delta(response, '工作与生活的平衡') }
  else {
    observed.push(system)
    delta(response, system.includes('生活伙伴') ? '生活回复' : '使徒回复')
    if (body.messages.at(-1).content === '流式测试') { liveResponse = response; return }
  }
  response.end('data: ' + JSON.stringify({ choices: [{ delta: {}, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n')
})

/** Exercise actual Element Plus controls rather than manipulating component state. */
async function main() {
  await fs.mkdir(profile, { recursive: true })
  // Reproduce an existing profile list that predates the missing-built-in repair.
  const database = new DatabaseSync(path.join(profile, 'raven-watcher.sqlite3'))
  const aqi = { id: 'aqi', name: '阿七', assistant_name: '阿七', user_name: '你', role: '保留既有人格', instructions: '保留原有偏好' }
  const life = { id: 'life', name: '生活陪伴', assistant_name: '渡鸦', user_name: '你', role: '你是一位温和自然的生活伙伴。', instructions: '适度关心，尊重用户。' }
  database.exec('CREATE TABLE documents (id TEXT PRIMARY KEY,value TEXT NOT NULL)')
  database.prepare('INSERT INTO documents VALUES (?,?)').run('settings', JSON.stringify({ personas: [aqi, life], default_persona_id: 'aqi', persona: aqi }))
  database.close()
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    application = await electron.launch({ executablePath: require('electron'), args: ['.', `--user-data-dir=${profile}`, '--test-hidden'], cwd: root, timeout: 45000 })
    const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.locator('.composer textarea').waitFor()
    await page.evaluate(port => window.desktop.saveConnection({ connection: { id: 'default', name: '人格测试', base_url: `http://127.0.0.1:${port}/v1`, model: 'chat-only', timeout: 120 }, apiKey: 'test-key' }), server.address().port)
    await page.reload()
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await page.getByRole('tab', { name: '人格', exact: true }).click()
    assert.match(await page.locator('.persona-list .profile').first().innerText(), /希灵使徒/)
    const saveAll = page.locator('.persona-list').getByRole('button', { name: '保存全部人格', exact: true })
    assert.equal(await saveAll.isEnabled(), true, 'Unchanged profiles may be saved')
    await saveAll.click()
    await page.getByText('人格已保存，将用于后续回复。', { exact: true }).waitFor()
    assert.equal(await page.locator('.persona-list').getByRole('button', { name: '删除', exact: true }).count(), 0)
    await page.locator('.editor').getByRole('button', { name: '已是默认', exact: true }).waitFor()
    assert.equal(await page.locator('.editor input').first().inputValue(), '阿七', 'Upgrading must preserve the existing default')
    await page.locator('.persona-list .profile').filter({ hasText: '希灵使徒' }).click()
    const editor = page.locator('.personas-workspace .editor')
    assert.match(await editor.locator('textarea').first().inputValue(), /理性/)
    await page.getByRole('button', { name: '复制', exact: true }).click()
    await editor.locator('input').first().fill('自定义使徒')
    await page.getByRole('button', { name: '设为默认', exact: true }).click()
    await saveAll.click()
    await page.getByText('人格已保存，将用于后续回复。', { exact: true }).waitFor()
    await page.getByRole('link', { name: '← 返回对话', exact: true }).click()
    await page.locator('.persona-selector').filter({ hasText: '自定义使徒' }).waitFor()
    if (multiPersona) {
    await page.locator('.persona-selector .el-select__caret').click()
    await page.getByRole('option', { name: '希灵使徒', exact: true }).click()
    await page.getByText('希灵使徒来了', { exact: true }).waitFor()
    await page.locator('.persona-selector .el-select__wrapper:not(.is-disabled)').waitFor()
    await page.locator('.chat header').click()
    await page.locator('.el-select-dropdown:visible').waitFor({ state: 'hidden' })
    await page.locator('.persona-selector .el-select__caret').click()
    await page.getByRole('option', { name: '自定义使徒', exact: true }).click()
    await page.getByText('自定义使徒离开了', { exact: true }).waitFor()
    await page.locator('.persona-selector .el-select__wrapper:not(.is-disabled)').waitFor()
    await page.locator('.chat header').click()
    await page.locator('.el-select-dropdown:visible').waitFor({ state: 'hidden' })
    } else {
      await page.locator('.persona-selector .el-select__caret').click()
      await page.getByRole('option', { name: '希灵使徒', exact: true }).click()
      await page.locator('.persona-selector').filter({hasText:'希灵使徒'}).waitFor()
      assert.equal(await page.locator('.persona-selector .el-tag').count(),0)
    }
    await page.locator('.composer textarea').fill('流式测试')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('使徒回复', { exact: true }).waitFor()
    if (multiPersona) {
    await page.locator('.persona-selector .el-select__caret').click()
    await page.getByRole('option', { name: '生活陪伴', exact: true }).click()
    await page.getByText('生活陪伴来了', { exact: true }).waitFor()
    await page.locator('.persona-selector .el-select__wrapper:not(.is-disabled)').waitFor()
    await page.locator('.chat header').click()
    await page.locator('.el-select-dropdown:visible').waitFor({ state: 'hidden' })
    await page.locator('.persona-selector .el-select__caret').click()
    await page.getByRole('option', { name: '希灵使徒', exact: true }).click()
    await page.getByText('希灵使徒离开了', { exact: true }).waitFor()
    await page.locator('.persona-selector .el-select__wrapper:not(.is-disabled)').waitFor()
    await page.locator('.chat header').click()
    await page.locator('.el-select-dropdown:visible').waitFor({ state: 'hidden' })
    } else {
      await page.locator('.persona-selector .el-select__caret').click()
      await page.getByRole('option', { name: '生活陪伴', exact: true }).click()
      await page.locator('.persona-selector').filter({hasText:'生活陪伴'}).waitFor()
    }
    assert.equal(await page.locator('.message.assistant .label').last().innerText(), '希灵使徒')
    liveResponse.end('data: ' + JSON.stringify({ choices: [{ delta: {}, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n')
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'detached' })
    await page.locator('.chat header strong').filter({ hasText: '工作与生活的平衡' }).waitFor()
    await page.locator('.composer textarea').fill('今天有点累')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('生活回复', { exact: true }).waitFor()
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'detached' })
    assert.deepEqual(await page.locator('.message.assistant .label').allTextContents().then(items => items.map(item => item.trim())), ['希灵使徒', '渡鸦'])
    await page.reload()
    await page.getByText('生活回复', { exact: true }).waitFor()
    assert.match(await page.locator('.persona-selector').innerText(), /生活陪伴/)
    assert.equal(await page.locator('.chat header strong').innerText(), '工作与生活的平衡')
    for (const width of [960, 1280, 1600]) {
      await application.evaluate(({ BrowserWindow }, width) => BrowserWindow.getAllWindows()[0].setSize(width, 860), width)
      await page.waitForFunction(width => innerWidth === width, width)
      const layout = await page.evaluate(() => {
        const boxes = ['.capability-trigger', '.persona-selector', '.model-trigger', '.send-button'].map(selector => document.querySelector(selector).getBoundingClientRect())
        return { overflow: document.documentElement.scrollWidth > innerWidth, centers: boxes.map(item => item.y + item.height / 2), bounds: boxes.map(item => [item.left, item.right]) }
      })
      assert.equal(layout.overflow, false)
      assert.ok(Math.max(...layout.centers) - Math.min(...layout.centers) < 2)
      for (let i = 1; i < layout.bounds.length; i++) assert.ok(layout.bounds[i][0] >= layout.bounds[i - 1][1] - 1, JSON.stringify(layout))
    }
    await page.screenshot({ path: path.join(root, '.cache/personas-chat.png') })
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await page.getByRole('tab', { name: '人格', exact: true }).click()
    assert.match(await page.locator('.persona-list .profile').first().innerText(), /希灵使徒/)
    assert.equal(await saveAll.isEnabled(), true)
    const listLayout = await page.locator('.persona-list').evaluate(node => {
      const profiles = node.querySelectorAll('.profile')
      const last = profiles[profiles.length - 1].getBoundingClientRect()
      const save = node.querySelector('.save-actions').getBoundingClientRect()
      return { last: last.bottom, save: save.top }
    })
    assert.ok(listLayout.save >= listLayout.last && listLayout.save - listLayout.last < 32, 'Save follows the list naturally')
    await page.screenshot({ path: path.join(root, '.cache/personas-settings.png') })
    await page.getByRole('button', { name: '新增人格', exact: true }).click()
    await page.getByRole('link', { name: '← 返回对话', exact: true }).click()
    await page.getByRole('dialog', { name: '离开设置' }).getByRole('button', { name: '继续编辑', exact: true }).click()
    await page.locator('.editor').getByRole('button', { name: '删除', exact: true }).click()
    await page.getByRole('dialog', { name: '删除人格' }).getByRole('button', { name: '删除', exact: true }).click()
    for (let index = 0; index < 20; index++) await page.getByRole('button', { name: '复制', exact: true }).click()
    for (const width of [960, 1280, 1600]) {
      await application.evaluate(({ BrowserWindow }, width) => BrowserWindow.getAllWindows()[0].setSize(width, 860), width)
      await page.waitForFunction(width => innerWidth === width, width)
      const layout = await page.evaluate(() => {
        const list = document.querySelector('.persona-list')
        const editor = document.querySelector('.personas-workspace .editor')
        const row = editor.querySelector('.persona-name-row')
        const nameBoxes = [...row.children].map(item => item.getBoundingClientRect())
        const listButtons = [...list.querySelector('.actions').children].map(item => item.getBoundingClientRect())
        const save = list.querySelector('.save-actions button').getBoundingClientRect()
        editor.scrollTop = 150; list.scrollTop = 0
        const editorScroll = editor.scrollTop
        const listBefore = list.scrollTop
        list.scrollTop = 140
        return { moduleRight: editor.closest('.settings-module').getBoundingClientRect().right, moduleWidth: editor.closest('.settings-module').getBoundingClientRect().width, right: editor.getBoundingClientRect().right, outerRight: document.querySelector('.el-tabs__content').getBoundingClientRect().right, width: innerWidth, nameCenters: nameBoxes.map(item => item.y + item.height / 2), nameOverlap: nameBoxes.some((item, index) => index && item.left < nameBoxes[index - 1].right), halfDifference: Math.abs(listButtons[0].width - listButtons[1].width), saveWidth: save.width, actionWidth: list.querySelector('.save-actions').getBoundingClientRect().width, rowHeight: list.querySelector('.profile').getBoundingClientRect().height, editorScroll, editorAfter: editor.scrollTop, listBefore, listAfter: list.scrollTop, outerScroll: document.querySelector('.el-tabs__content').scrollTop, mainScroll: document.querySelector('.main').scrollTop }
      })
      assert.ok(Math.abs(layout.right - layout.moduleRight) < 2 && layout.moduleWidth >= 979 && layout.moduleWidth <= 1441 && Math.abs(layout.outerRight - width) < 2, JSON.stringify(layout))
      assert.ok(Math.max(...layout.nameCenters) - Math.min(...layout.nameCenters) < 2 && !layout.nameOverlap, JSON.stringify(layout))
      assert.ok(layout.halfDifference < 2 && Math.abs(layout.saveWidth - layout.actionWidth) < 2 && layout.rowHeight <= 38, JSON.stringify(layout))
      assert.ok(layout.editorScroll > 100 && layout.listBefore === 0 && layout.listAfter > 100 && layout.editorAfter === layout.editorScroll && layout.outerScroll === 0 && layout.mainScroll === 0, JSON.stringify(layout))
      await page.locator('.personas-workspace .editor').evaluate(node => { node.scrollTop = 0 })
      await page.locator('.persona-list').evaluate(node => { node.scrollTop = 0 })
    }
    await page.screenshot({ path: path.join(root, '.cache/personas-independent-scroll.png') })
    assert.deepEqual(errors, [])
    assert.match(observed[0], /指挥官/)
    assert.match(observed[1], /生活伙伴/)
    console.log('Persona smoke passed: templates, copy/edit/default, conversation override, in-flight switching, historical names, first-turn title, reload, draft protection, deletion and 960/1280/1600 layout.')
  } finally { if (liveResponse && !liveResponse.writableEnded) liveResponse.end(); if (application) await application.close(); await new Promise(resolve => server.close(resolve)) }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
