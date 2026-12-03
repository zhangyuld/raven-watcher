/** Portable backups of the account registry and every registered workspace. */
const { app, dialog, safeStorage } = require('electron')
const fs = require('node:fs/promises')
const path = require('node:path')
const { randomBytes } = require('node:crypto')
const { createAccounts, validateRegistry } = require('./accounts.cjs')
const { askPassword } = require('./migration-password.cjs')
const { portableProcess } = require('./portable-process.cjs')
const data = require('./data-package.cjs')

const DB = 'raven-watcher.sqlite3'
const LIMIT = 256 * 1024 * 1024
const FORMAT = 'raven-site-v1'
/** @typedef {{zip:Buffer,keys:Record<string,string>}} BackupWorkspace */
/** @typedef {import('../frontend/src/api/desktop/siteBackupTypes').SiteBackupSelection} BackupSelection */

/** Format the backup filename timestamp in the desktop's local time. */
function backupTimestamp(date) {
  const parts = [date.getMonth() + 1, date.getDate(), date.getHours(), date.getMinutes()]
  return String(date.getFullYear()).padStart(4, '0') + parts.map(value => String(value).padStart(2, '0')).join('')
}

/** Return null only for a missing file. */
async function stat(file) {
  return fs.lstat(file).catch(error => { if (error.code === 'ENOENT') return null; throw error })
}

/** Resolve an account directory with the same layout as the account service. */
async function workspace(root, id) {
  return id === 'legacy' ? root : data.owned(await data.owned(root, 'accounts'), id)
}

/** Snapshot all provisioned databases while the application's services are stopped. */
async function exportSite(root, resources, packaged, temporary, password, destination) {
  const registry = JSON.parse(await fs.readFile(await data.owned(root, 'accounts.json'), 'utf8'))
  const accounts = createAccounts({ directory: root })
  await accounts.start()
  const entries = [], buffers = [], keys = Object.create(null)
  let total = 0
  for (const account of accounts.list()) {
    const directory = await workspace(root, account.id)
    if (!await stat(await data.owned(directory, DB))) {
      if (account.id === 'legacy' || await stat(directory)) throw new Error('账户数据目录缺少数据库')
      entries.push({ id: account.id, size: 0, keys: [] })
      continue
    }
    const archive = await data.owned(temporary, account.id + '.zip')
    const snapshot = await portableProcess(resources, packaged, { action: 'snapshot', source: directory, output: archive })
    const credentials = snapshot.credentials
    if (account.id === 'legacy' && !Object.keys(credentials).length) {
      const legacy = await fs.readFile(await data.owned(directory, 'credential.bin')).catch(error => { if (error.code === 'ENOENT') return null; throw error })
      if (legacy) credentials.default = legacy.toString('base64')
    }
    const keyMap = []
    for (const [id, encrypted] of Object.entries(credentials)) {
      const token = randomBytes(16).toString('hex')
      keys[token] = (await safeStorage.decryptStringAsync(Buffer.from(encrypted, 'base64'))).result
      keyMap.push([id, token])
    }
    const size = (await fs.stat(archive)).size
    total += size
    if (total > LIMIT) throw new Error('整站压缩备份超过256MB')
    buffers.push(await fs.readFile(archive))
    entries.push({ id: account.id, size, keys: keyMap })
  }
  const manifest = Buffer.from(JSON.stringify({ format: FORMAT, registry, entries }))
  if (manifest.length > 8 * 1024 * 1024) throw new Error('整站备份清单过大')
  const size = Buffer.alloc(4)
  size.writeUInt32BE(manifest.length)
  const encrypted = data.seal(Buffer.concat([size, manifest, ...buffers]), keys, password, app.getVersion())
  const pending = destination + '.' + randomBytes(8).toString('hex') + '.tmp'
  try {
    await fs.writeFile(pending, encrypted, { flag: 'wx', mode: 0o600 })
    await fs.rename(pending, destination)
  } finally { await fs.rm(pending, { force: true }) }
}

/** Read and authenticate the archive before exposing any preview metadata. @param {string} file @param {string} password */
async function openSite(file, password) {
  const handle = await fs.open(file, 'r')
  let raw
  try {
    const info = await handle.stat()
    if (!info.isFile() || info.size > LIMIT + 2 * 1024 * 1024) throw new Error('备份文件过大或无效')
    raw = Buffer.allocUnsafe(info.size)
    for (let offset = 0; offset < raw.length;) {
      const { bytesRead } = await handle.read(raw, offset, raw.length - offset, offset)
      if (!bytesRead) throw new Error('备份文件在读取时发生变化')
      offset += bytesRead
    }
    const extra = await handle.read(Buffer.alloc(1), 0, 1, raw.length)
    if (extra.bytesRead) throw new Error('备份文件在读取时发生变化')
  } finally { await handle.close() }
  const { zip: payload, credentials, metadata } = data.open(raw, password, app.getVersion())
  if (payload.length < 5) throw new Error('整站备份格式无效')
  const length = payload.readUInt32BE(0)
  if (length < 2 || length > 8 * 1024 * 1024 || 4 + length > payload.length) throw new Error('整站备份清单无效')
  const manifest = JSON.parse(payload.subarray(4, 4 + length))
  if (manifest.format !== FORMAT || !Array.isArray(manifest.entries) || !manifest.registry) throw new Error('请选择整站备份文件')
  const list = validateRegistry(manifest.registry).accounts.map(({ id, username }) => ({ id, username }))
  const ids = new Set(list.map(account => account.id))
  if (manifest.entries.length !== ids.size) throw new Error('备份账户清单不完整')
  let offset = 4 + length
  const workspaces = new Map(), tokens = new Set()
  for (const entry of manifest.entries) {
    if (!entry || !ids.delete(entry.id) || !Number.isSafeInteger(entry.size) || entry.size < 0 || offset + entry.size > payload.length || !Array.isArray(entry.keys)) throw new Error('备份账户资料无效')
    if (entry.size === 0) {
      if (entry.id === 'legacy' || entry.keys.length) throw new Error('备份账户缺少数据库')
      continue
    }
    const keys = Object.create(null)
    for (const pair of entry.keys) {
      if (!Array.isArray(pair) || pair.length !== 2) throw new Error('备份密钥清单无效')
      const [id, token] = pair
      if (typeof id !== 'string' || !/^[a-zA-Z0-9_-]{1,80}$/.test(id) || typeof token !== 'string' || !/^[a-f0-9]{32}$/.test(token) || !Object.hasOwn(credentials, token) || Object.hasOwn(keys, id) || tokens.has(token)) throw new Error('备份密钥清单无效')
      tokens.add(token)
      keys[id] = credentials[token]
    }
    workspaces.set(entry.id, { zip: payload.subarray(offset, offset + entry.size), keys })
    offset += entry.size
  }
  if (ids.size || offset !== payload.length || tokens.size !== Object.keys(credentials).length) throw new Error('备份账户资料不完整')
  return { metadata, registry: manifest.registry, accounts: list, workspaces }
}

/** Extract one verified account and bind its credentials and paths to this installation.
 * @param {string} resources @param {boolean} packaged @param {string} temporary
 * @param {string} destination @param {string} target @param {BackupWorkspace} source @param {boolean} [includeKeys]
 */
async function stageWorkspace(resources, packaged, temporary, destination, target, source, includeKeys = true) {
  const archive = await data.owned(temporary, 'workspace.zip')
  const keys = Object.create(null)
  if (includeKeys) {
    for (const [id, key] of Object.entries(source.keys)) keys[id] = (await safeStorage.encryptStringAsync(key)).toString('base64')
  }
  await fs.writeFile(archive, source.zip, { flag: 'wx', mode: 0o600 })
  try { await portableProcess(resources, packaged, { action: 'stage', archive, destination, final_root: target, credentials: keys }) }
  finally { await fs.rm(archive, { force: true }) }
}

/** Open the file and password dialogs without stopping the local service.
 * @param {import('electron').BrowserWindow} window @param {() => void} authorize
 */
async function previewSiteBackup(window, authorize) {
  const { canceled, filePaths } = await dialog.showOpenDialog(window, { filters: [{ name: '渡鸦整站备份', extensions: ['raven'] }], properties: ['openFile'] })
  if (canceled || !filePaths[0]) return null
  const password = await askPassword(false, true)
  if (password === null) return null
  authorize()
  return openSite(filePaths[0], password)
}

/** Run the native, administrator-authorized file workflow.
 * @param {{root:string,resources:string,packaged:boolean,window:import('electron').BrowserWindow,archive?:Awaited<ReturnType<typeof openSite>>,selection?:BackupSelection,authorize:()=>void,offline:(action:(verify:()=>Promise<void>)=>Promise<string|void>,restoring?:boolean)=>Promise<string|void>}} options
 */
async function siteBackup({ root, resources, packaged, window, archive, selection, authorize, offline }) {
  const filters = [{ name: '渡鸦整站备份', extensions: ['raven'] }]
  let file, password
  if (!archive) {
    const save = await dialog.showSaveDialog(window, { filters, defaultPath: `Raven-Watcher-${backupTimestamp(new Date())}.raven` })
    if (save.canceled || !save.filePath) return null
    file = save.filePath
    const relative = path.relative(root, await fs.realpath(path.dirname(file)))
    if (!relative.startsWith('..' + path.sep) && relative !== '..' && !path.isAbsolute(relative)) throw new Error('请选择渡鸦数据目录以外的位置')
    password = await askPassword(true, true)
    if (password === null) return null
  } else if (!selection) throw new Error('缺少恢复范围')
  authorize()
  if (!await safeStorage.isAsyncEncryptionAvailable()) throw new Error('系统安全存储不可用')
  const id = randomBytes(16).toString('hex')
  const stage = await data.owned(root, '.migration-stage-' + id)
  const temporary = await data.owned(root, '.site-backup-' + id)
  await fs.mkdir(temporary)
  try {
    if (!archive) {
      await offline(() => exportSite(root, resources, packaged, temporary, password, file))
      await dialog.showMessageBox(window, { type: 'info', message: '整站备份已导出', detail: file, buttons: ['确定'] })
      return { message: '整站备份已导出' }
    }
    const whole = selection.mode === 'whole'
    const backup = await offline(async verify => {
      if (whole) {
        await stageWorkspace(resources, packaged, temporary, stage, root, archive.workspaces.get('legacy'))
        for (const [accountId, source] of archive.workspaces) {
          if (accountId === 'legacy') continue
          const destination = path.join(stage, 'accounts', accountId)
          await stageWorkspace(resources, packaged, temporary, destination, await workspace(root, accountId), source)
        }
        await data.writeJson(stage, 'accounts.json', { ...archive.registry, binding: randomBytes(32).toString('hex') })
        return data.install(root, stage, id, -1, id, true, verify)
      }
      const target = await workspace(root, selection.target)
      const source = await data.owned(temporary, 'source')
      const settings = selection.modules.includes('settings')
      await stageWorkspace(resources, packaged, temporary, source, target, archive.workspaces.get(selection.source), settings)
      const { directories } = await portableProcess(resources, packaged, { action: 'select', source, destination: stage, final_root: target, modules: selection.modules })
      return data.install(root, stage, id, -1, id, false, undefined, { id: selection.target, directories, settings })
    }, whole)
    const message = whole ? '整站数据已恢复，请使用备份中的账号重新登录' : '所选模块已恢复'
    await dialog.showMessageBox(window, { type: 'info', message, detail: `回滚副本：${backup}`, buttons: ['确定'] })
    return { message }
  } finally {
    await fs.rm(await data.owned(root, path.basename(temporary)), { recursive: true, force: true })
    // If rollback itself failed, retain the stage for startup recovery.
    if (!await stat(await data.owned(root, '.migration-journal.json'))) {
      await fs.rm(await data.owned(root, path.basename(stage)), { recursive: true, force: true })
    }
  }
}

module.exports = { siteBackup, previewSiteBackup, workspace, openSite, exportSite, stageWorkspace }
