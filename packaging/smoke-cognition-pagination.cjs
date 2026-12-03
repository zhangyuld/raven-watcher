/** Exercise real server-backed paging, complete graphs and remote entity choices in isolated Electron. */
const { _electron: electron } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `cognition-pagination-${Date.now()}`)
let application

/** Read or mutate only the disposable application's authenticated backend. */
async function api(route, method = 'GET', body) {
  const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
  return page.evaluate(async ({ route, method, body }) => {
    const runtime = await window.desktop.getRuntime()
    const response = await fetch(runtime.baseUrl + route, { method, headers: { Authorization: `Bearer ${runtime.token}`, 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })
    if (!response.ok) throw new Error(await response.text())
    return response.json()
  }, { route, method, body })
}

/** Wait for completed data loads before asserting the controlled page's visible row count. */
async function rows(page, count) {
  await page.waitForFunction(count => document.querySelectorAll('.cognition-workspace article:not([style*="display: none"])').length >= count, count)
  await page.waitForFunction(count => [...document.querySelectorAll('.cognition-workspace article')].filter(item => item.getClientRects().length).length === count, count)
}

/** Cover all default pages, filters, tail deletion, full graph and off-page endpoint selection. */
async function main() {
  try {
    application = await electron.launch({ executablePath: require('electron'), args: ['.', `--user-data-dir=${profile}`, '--test-hidden'], cwd: root, timeout: 45000 })
    const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.locator('.composer textarea').waitFor()
    const entities = []
    for (let i = 0; i < 111; i++) entities.push(await api('/cognition/entities', 'POST', { name: `Entity-${String(i).padStart(3, '0')}`, entity_type: '测试', aliases: [] }))
    for (let i = 1; i < 111; i++) await api('/cognition/relations', 'POST', { subject_id: entities[0].id, object_id: entities[i].id, predicate: '关联' })
    for (let i = 0; i < 51; i++) await api('/cognition/memories', 'POST', { category: '测试', key: `key${i}`, content: `Memory ${i}` })
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await page.getByRole('tab', { name: '长期记忆', exact: true }).click()
    await rows(page, 50)
    const memoryPager = page.locator('[aria-label="长期记忆分页"]')
    await memoryPager.locator('.btn-next').click()
    await rows(page, 1)
    await page.locator('.cognition-workspace article:visible').getByRole('button', { name: '删除', exact: true }).click()
    await page.locator('.el-message-box').getByRole('button', { name: '删除', exact: true }).click()
    await rows(page, 50)
    assert.equal((await memoryPager.locator('.number.is-active').textContent()).trim(), '1')
    await page.getByRole('tab', { name: '知识图谱', exact: true }).click()
    await require('./test-canvas.cjs').waitCanvas(page,111,110)
    await page.locator('.graph-tabs').getByRole('tab', { name: '实体', exact: true }).click()
    await rows(page, 50)
    const entityPager = page.locator('[aria-label="实体分页"]')
    await entityPager.locator('.btn-next').click()
    await page.waitForFunction(() => document.querySelector('[aria-label="实体分页"] .number.is-active')?.textContent.trim() === '2')
    const search = page.getByPlaceholder('按关键词、名称、别名搜索', { exact: true }).filter({ visible: true })
    await search.fill('Entity-000')
    await search.press('Enter')
    await rows(page, 1)
    assert.equal((await entityPager.locator('.number.is-active').textContent()).trim(), '1')
    await search.fill('')
    await search.press('Enter')
    await rows(page, 50)
    await entityPager.locator('.el-select').click()
    await page.getByRole('option', { name: '20/page', exact: true }).click()
    await rows(page, 20)
    await page.locator('.cognition-workspace article:visible').first().getByRole('button', { name: '合并', exact: true }).click()
    const merge = page.getByRole('dialog').filter({ hasText: '合并实体' })
    await merge.locator('.entity-select input').fill('Entity-000')
    await page.getByRole('option', { name: 'Entity-000 · 测试', exact: true }).waitFor()
    await page.getByRole('option', { name: 'Entity-000 · 测试', exact: true }).click()
    await merge.getByRole('button', { name: '取消', exact: true }).click()
    await merge.waitFor({ state: 'hidden' })
    await page.locator('.graph-tabs').getByRole('tab', { name: '关系', exact: true }).click()
    await rows(page, 50)
    await page.locator('[aria-label="关系分页"] .btn-next').click()
    await page.waitForFunction(() => document.querySelector('[aria-label="关系分页"] .number.is-active')?.textContent.trim() === '2')
    await page.locator('.cognition-workspace article:visible').first().getByRole('button', { name: '编辑', exact: true }).click()
    const editor = page.getByRole('dialog').filter({ hasText: '编辑事实' })
    await editor.locator('.entity-select').first().getByText('Entity-000 · 测试', { exact: true }).waitFor()
    await editor.getByRole('button', { name: 'Close this dialog', exact: true }).click()
    await editor.waitFor({ state: 'hidden' })
    await page.locator('.graph-tabs').getByRole('tab', { name: '图谱', exact: true }).click()
    await require('./test-canvas.cjs').waitCanvas(page,111,110)
    await page.locator('.graph-view').getByRole('button',{name:'适应全图',exact:true}).click()
    await require('./test-canvas.cjs').clickNode(page,'Entity-000')
    const details = page.locator('.el-drawer:visible')
    await details.getByText('关联关系 · 110', { exact: true }).waitFor()
    assert.equal(await details.locator('.relation-item').count(), 50)
    await details.locator('[aria-label="实体关联关系分页"] .btn-next').click()
    await page.waitForFunction(() => document.querySelector('[aria-label="实体关联关系分页"] .number.is-active')?.textContent.trim() === '2')
    assert.equal(await details.locator('.relation-item').count(), 50)
    await details.getByRole('button', { name: 'Close this dialog', exact: true }).click()
    assert.deepEqual(errors, [])
    console.log('Cognition pagination passed: 50 default rows in all three lists, paging, size/filter resets, deleted tail clamping, remote old-entity selection and complete 111-node/110-edge canvas.')
  } catch (error) {
    if (application) {
      const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
      await page.screenshot({ path: path.join(root, '.cache/cognition-pagination-failure.png') })
      console.error(await page.locator('.cognition-workspace:visible').innerText())
    }
    throw error
  } finally { if (application) await application.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
