/** Real Electron profiles with different encryption keys, including a partially broken migrated vault. */
const { _electron: electron } = require('playwright')
const { DatabaseSync } = require('node:sqlite')
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const root = path.resolve(__dirname, '..')
const directory = path.join(root, '.cache', `credential-smoke-${Date.now()}`)
let instance

/** Launch the same production entry point with an isolated real Chromium encryption context. */
async function launch(profile, source) {
  instance = await electron.launch({ executablePath: process.env.AGENT_PACKAGED_APP || require('electron'), args: [...(process.env.AGENT_PACKAGED_APP ? [] : ['.']), `--user-data-dir=${profile}`, ...(source ? [`--legacy-user-data-dir=${source}`] : []), '--test-hidden'], cwd: root, timeout: 60000 })
  const page = await instance.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
  await page.waitForFunction(() => !!window.desktop)
  return page
}
/** Keep key material inside the application; return only non-secret availability. */
async function status(page, id) { return page.evaluate(value => window.desktop.credentialStatus(value), id) }
/** Close the actual Electron process before reading profile files. */
async function close() { await instance.close(); instance = undefined }
/** Read only the protected encryption context for equality assertions, never log it. */
async function context(profile) { return JSON.parse(await fs.readFile(path.join(profile, 'Local State'), 'utf8')).os_crypt.encrypted_key }
/** Read one JSON document with all connections already closed. */
function document(profile, id) {
  const db = new DatabaseSync(path.join(profile, 'raven-watcher.sqlite3'))
  try { return JSON.parse(db.prepare('SELECT value FROM documents WHERE id=?').get(id).value) }
  finally { db.close() }
}
async function main() {
  await fs.mkdir(directory, { recursive: true })
  const source = path.join(directory, 'old'), fresh = path.join(directory, 'fresh'), migrated = path.join(directory, 'already-migrated')
  try {
    let page = await launch(source)
    await page.evaluate(async () => {
      const connection = { id: 'default', name: '历史连接', model: 'mock-model', timeout: 120, base_url: 'https://example.invalid/v1' }
      await window.desktop.saveConnection({ connection, apiKey: 'historical-smoke-key' })
      const runtime = await window.desktop.getRuntime()
      await fetch(runtime.baseUrl + '/conversations', { method: 'POST', headers: { Authorization: `Bearer ${runtime.token}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ title: '应保留的历史对话' }) })
    })
    await close()
    const originalCipher = document(source, 'credentials').default
    await fs.rename(path.join(source, 'raven-watcher.sqlite3'), path.join(source, 'workbench.sqlite3'))
    const sourceContext = await context(source)
    page = await launch(fresh, source)
    assert.ok((await status(page, 'default')).has_key, 'Fresh migration must preserve decryption context')
    assert.ok((await context(fresh)) === sourceContext, 'A fresh profile must inherit its historical context before initialization')
    await page.getByRole('button', { name: '应保留的历史对话', exact: true }).waitFor()
    await close()
    page = await launch(migrated)
    const localCipher = await instance.evaluate(async ({ safeStorage }) => (await safeStorage.encryptStringAsync('new-context-smoke-key')).toString('base64'))
    await close()
    const newContext = await context(migrated)
    assert.ok(newContext !== sourceContext, 'Recovery must exercise two different real contexts')
    await fs.copyFile(path.join(source, 'workbench.sqlite3'), path.join(migrated, 'raven-watcher.sqlite3'))
    const db = new DatabaseSync(path.join(migrated, 'raven-watcher.sqlite3'))
    const settings = JSON.parse(db.prepare('SELECT value FROM documents WHERE id=?').get('settings').value)
    settings.connections.push({ ...settings.connections[0], id: 'native', name: '新目录连接' }, { ...settings.connections[0], id: 'broken', name: '损坏连接' })
    const brokenCipher = Buffer.from('not-a-valid-encrypted-key').toString('base64')
    db.prepare('UPDATE documents SET value=? WHERE id=?').run(JSON.stringify(settings), 'settings')
    db.prepare('UPDATE documents SET value=? WHERE id=?').run(JSON.stringify({ default: originalCipher, native: localCipher, broken: brokenCipher }), 'credentials')
    db.close()
    page = await launch(migrated, source)
    assert.ok((await status(page, 'default')).has_key, 'Historical context worker must recover the migrated key')
    assert.ok((await status(page, 'native')).has_key, 'Recovery must retain credentials created in the new profile')
    assert.ok(!(await status(page, 'broken')).has_key, 'One malformed ciphertext must not prevent startup')
    assert.ok((await status(page, 'broken')).warning.includes('重新填写'), 'A failed key needs an actionable warning')
    await close()
    assert.ok((await context(migrated)) === newContext, 'Never replace an existing new-profile encryption context')
    assert.ok((await context(source)) === sourceContext, 'Never mutate the original source context')
    const after = document(migrated, 'credentials')
    assert.ok(after.default !== originalCipher, 'Recovered keys must be re-encrypted into the new context')
    assert.ok(after.broken === brokenCipher, 'Keep failed ciphertext for recovery')
    assert.ok(document(migrated, 'credential_backups').default.includes(originalCipher), 'Archive replaced ciphertext atomically')
    page = await launch(migrated)
    assert.ok((await status(page, 'default')).has_key, 'Recovered keys must survive restart without the source')
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await page.getByRole('tab', { name: '模型设置', exact: true }).click()
    await page.locator('.profile').filter({ hasText: '损坏连接' }).click()
    await page.locator('.credential-warning').waitFor()
    await page.locator('.connection-form input[type=password]').fill('repaired-smoke-key')
    await page.getByRole('button', { name: '保存连接', exact: true }).click()
    await page.getByText('连接方案已保存，激活状态保持不变。').waitFor()
    await page.locator('.credential-warning').waitFor({ state: 'detached' })
    assert.ok((await status(page, 'broken')).has_key, 'Saving a replacement key must clear the recovery warning')
    await close()
    console.log('Credential smoke passed: fresh context migration, already-migrated mixed vault recovery, original-context preservation, ciphertext backups, restart and UI repair.')
  } finally { if (instance) await close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
