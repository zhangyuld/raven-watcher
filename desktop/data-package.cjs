/** Authenticated portable envelope and recoverable allowlisted business replacement. */
const fs = require('node:fs/promises')
const path = require('node:path')
const { randomBytes, scryptSync, createCipheriv, createDecipheriv } = require('node:crypto')
const MAGIC = Buffer.from('RAVEND01')
const BUSINESS = ['raven-watcher.sqlite3', 'attachments', 'knowledge', 'memory', 'tools', 'skills', 'workspaces']
const EXISTING = [...BUSINESS, 'raven-watcher.sqlite3-wal', 'raven-watcher.sqlite3-shm', 'credential.bin', 'migration.json']
const SITE = ['accounts.json', 'accounts']
/** Reject oversized or weak password input without retaining it in configuration. @param {string} password @returns {void} */
function checkPassword(password) { if (typeof password !== 'string' || password.length < 12 || password.length > 1024) throw new Error('迁移密码需为12–1024个字符') }
/** Derive an independent key for each archive with fixed bounded scrypt parameters. @param {string} password @param {Buffer} salt @returns {Buffer} */
function key(password, salt) { checkPassword(password); return scryptSync(password, salt, 32, { N: 32768, r: 8, p: 1, maxmem: 64 * 1024 * 1024 }) }
/** Encrypt credentials and file archive together; authenticate all public metadata. @param {Buffer} zip @param {Record<string,string>} credentials @param {string} password @param {string} version @returns {Buffer} */
function seal(zip, credentials, password, version) {
  if (zip.length > 256 * 1024 * 1024) throw new Error('迁移压缩包超过256MB')
  if (!credentials || typeof credentials !== 'object' || Array.isArray(credentials) || Object.entries(credentials).some(([id,value]) => !/^[a-zA-Z0-9_-]{1,80}$/.test(id) || typeof value !== 'string' || !value.trim() || value.length > 4096)) throw new Error('已保存的模型密钥格式无效，请重新保存')
  const secret = Buffer.from(JSON.stringify(credentials))
  if (secret.length > 512000) throw new Error('密钥资料过大')
  const size = Buffer.alloc(4); size.writeUInt32BE(secret.length)
  const salt = randomBytes(16), iv = randomBytes(12)
  const metadata = { format: 1, id: randomBytes(16).toString('hex'), version, created_at: new Date().toISOString(), salt: salt.toString('hex'), iv: iv.toString('hex') }
  const header = Buffer.from(JSON.stringify(metadata)), length = Buffer.alloc(4); length.writeUInt32BE(header.length)
  const derived = key(password, salt)
  const cipher = createCipheriv('aes-256-gcm', derived, iv); cipher.setAAD(header)
  const encrypted = Buffer.concat([cipher.update(Buffer.concat([size, secret, zip])), cipher.final()])
  derived.fill(0); secret.fill(0)
  return Buffer.concat([MAGIC, length, header, cipher.getAuthTag(), encrypted])
}
/** Read public metadata only; trust it for display, never for filesystem destinations. @param {Buffer} buffer @returns {{metadata:{format:number,id:string,version:string,created_at:string,salt:string,iv:string},header:Buffer,offset:number}} */
function inspect(buffer) {
  if (buffer.length > 258 * 1024 * 1024 || buffer.length < 32 || !buffer.subarray(0,8).equals(MAGIC)) throw new Error('迁移包格式无效')
  const size = buffer.readUInt32BE(8)
  if (size > 4096 || size < 2 || 12 + size + 16 >= buffer.length) throw new Error('迁移包头无效')
  const header = buffer.subarray(12,12 + size), metadata = JSON.parse(header.toString())
  if (!metadata || metadata.format !== 1 || !/^[a-f0-9]{32}$/.test(metadata.id) || !/^[a-f0-9]{32}$/.test(metadata.salt) || !/^[a-f0-9]{24}$/.test(metadata.iv) || !/^\d+\.\d+\.\d+$/.test(metadata.version) || !Number.isFinite(Date.parse(metadata.created_at))) throw new Error('迁移包元信息无效')
  return { metadata, header, offset: 12 + size }
}
/** Verify authentication before returning any plaintext or accepting credentials. @param {Buffer} buffer @param {string} password @param {string} version @returns {{metadata:ReturnType<typeof inspect>['metadata'],credentials:Record<string,string>,zip:Buffer}} */
function open(buffer, password, version) {
  const { metadata, header, offset } = inspect(buffer)
  const derived = key(password, Buffer.from(metadata.salt,'hex'))
  let plaintext
  try {
    const decipher = createDecipheriv('aes-256-gcm', derived, Buffer.from(metadata.iv,'hex'))
    decipher.setAAD(header); decipher.setAuthTag(buffer.subarray(offset,offset + 16))
    plaintext = Buffer.concat([decipher.update(buffer.subarray(offset + 16)),decipher.final()])
  } catch { throw new Error('迁移密码错误或数据包已损坏') }
  finally { derived.fill(0) }
  const incoming = metadata.version.split('.').map(Number), current = version.split('.').map(Number)
  for (let index = 0; index < 3; index++) { if (incoming[index] > current[index]) throw new Error('数据包由更新版本生成，请升级应用'); if (incoming[index] < current[index]) break }
  if (plaintext.length < 4) throw new Error('迁移数据不完整')
  const size = plaintext.readUInt32BE(0)
  if (size > 512000 || 4 + size >= plaintext.length) throw new Error('迁移密钥资料无效')
  const credentials = JSON.parse(plaintext.subarray(4,4 + size).toString())
  if (!credentials || Array.isArray(credentials) || typeof credentials !== 'object' || Object.entries(credentials).some(([id,value]) => !/^[a-zA-Z0-9_-]{1,80}$/.test(id) || typeof value !== 'string' || !value.trim() || value.length > 4096)) throw new Error('迁移密钥资料无效')
  return { metadata, credentials, zip: plaintext.subarray(4 + size) }
}
/** Restrict recursive filesystem actions to a direct owned child, never linked directories. @param {string} root @param {string} name @returns {Promise<string>} */
async function owned(root, name) {
  const value = path.resolve(root,name)
  if (path.dirname(value) !== path.resolve(root)) throw new Error('迁移路径越界')
  const info = await fs.lstat(value).catch(error => { if (error.code !== 'ENOENT') throw error; return null })
  if (info?.isSymbolicLink()) throw new Error('迁移路径不能是链接或联接点')
  return value
}

/** Treat only absent paths as missing during migration and rollback. @param {string} file */
async function optionalStat(file) {
  return fs.lstat(file).catch(error => { if (error.code !== 'ENOENT') throw error; return null })
}
/** Allow Windows scanners time to release freshly staged files. */
async function move(source, destination) {
  for (let attempt = 0; ; attempt++) {
    try { await fs.rename(source, destination); return }
    catch (error) {
      if (process.platform !== 'win32' || !['EPERM', 'EBUSY', 'EACCES'].includes(error.code) || attempt >= 5) throw error
      await new Promise(resolve => setTimeout(resolve, 100 * (attempt + 1)))
    }
  }
}
/** Persist decision/journal atomically so a crash can be detected before database startup. @param {string} root @param {string} name @param {Record<string,unknown>} value @returns {Promise<void>} */
async function writeJson(root, name, value) {
  const target = await owned(root,name), temporary = await owned(root,name + '.tmp')
  await fs.writeFile(temporary, JSON.stringify(value), { mode: 0o600 }); await fs.rename(temporary,target)
}
/** Restore only moved backups, removing only package-installed objects. @param {string} root @returns {Promise<void>} */
async function recover(root) {
  const file = await owned(root,'.migration-journal.json')
  const journal = await fs.readFile(file,'utf8').then(JSON.parse).catch(error => { if (error.code === 'ENOENT') return null; throw error })
  if (!journal) return
  const extra = journal.site === true ? SITE : []
  if (!/^[a-f0-9]{32}$/.test(journal.id) || !Array.isArray(journal.originals) || !Array.isArray(journal.incoming) || journal.originals.some(name => ![...EXISTING, ...extra].includes(name)) || journal.incoming.some(name => ![...BUSINESS, ...extra].includes(name)) || !['replacing','committed'].includes(journal.phase) || journal.stage && !/^\.migration-stage-[a-f0-9]{16,32}$/.test(journal.stage)) throw new Error('迁移恢复日志无效，请保留数据并检查')
  const backup = await owned(root,`.migration-backup-${journal.id}`)
  const target = journal.target === undefined ? root : await moduleWorkspace(root, journal.target)
  if (journal.target !== undefined && (journal.site || !journal.stage)) throw new Error('模块迁移恢复日志无效')
  if (journal.phase !== 'committed') {
    for (const name of journal.incoming) {
      const previous = await optionalStat(await owned(backup, name))
      if (previous || !journal.originals.includes(name)) await fs.rm(await owned(target,name), { recursive: true, force: true })
    }
    for (const name of journal.originals) {
      const source = await owned(backup,name)
      if (await optionalStat(source)) await move(source,await owned(target,name))
    }
  } else if (!journal.site && journal.target === undefined) await writeJson(root,'.data-import-state.json',{ id: journal.packageId || journal.id, decision: 'imported', at: new Date().toISOString() })
  if (journal.stage) await fs.rm(await owned(root,journal.stage),{recursive:true,force:true,maxRetries:3})
  await fs.rm(await owned(root,`.migration-archive-${journal.id}.zip`),{force:true,maxRetries:3})
  await fs.rm(file,{ force:true })
}
/** Resolve only an existing account workspace owned by the site. @param {string} root @param {string} id */
async function moduleWorkspace(root, id) {
  if (id === 'legacy') return root
  if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) throw new Error('目标账号无效')
  const target = await owned(await owned(root, 'accounts'), id)
  if (!(await fs.lstat(target)).isDirectory()) throw new Error('目标账号目录无效')
  return target
}

/** Replace business state before Python starts, retaining the previous snapshot. @param {string} root @param {string} stage @param {string} id @param {number} failAfter Test-only failure checkpoint. @param {string} packageId @param {boolean} site @param {() => Promise<void>} verify @param {{id:string,directories:string[],settings:boolean}} [modules] @returns {Promise<string>} */
async function install(root, stage, id, failAfter = -1, packageId = id, site = false, verify = async () => {}, modules) {
  if (path.dirname(path.resolve(stage)) !== path.resolve(root) || !/^\.migration-stage-[a-f0-9]{16,32}$/.test(path.basename(stage)) || !/^[a-f0-9]{32}$/.test(id)) throw new Error('迁移暂存路径无效')
  const backup = await owned(root,`.migration-backup-${id}`)
  if (await optionalStat(backup)) throw new Error('该迁移备份已存在，请先检查或使用新数据包')
  const originals = [], incoming = []
  const extra = site ? SITE : []
  if (modules && (site || modules.directories.some(name => !BUSINESS.slice(1).includes(name)))) throw new Error('模块迁移范围无效')
  const target = modules ? await moduleWorkspace(root, modules.id) : root
  const selected = modules && new Set([BUSINESS[0], ...modules.directories])
  const existing = modules ? EXISTING.filter(name => selected.has(name) || [`${BUSINESS[0]}-wal`, `${BUSINESS[0]}-shm`].includes(name) || (modules.settings && name === 'credential.bin')) : [...EXISTING, ...extra]
  for (const name of existing) if (await optionalStat(await owned(target,name))) originals.push(name)
  for (const name of selected || [...BUSINESS, ...extra]) if (await optionalStat(await owned(stage,name))) incoming.push(name)
  if (!incoming.includes(BUSINESS[0])) throw new Error('迁移数据缺少数据库')
  await fs.mkdir(backup)
  if (!/^[a-f0-9]{32}$/.test(packageId)) throw new Error('迁移包标识无效')
  const journal = { id, packageId, stage: path.basename(stage), originals, incoming, phase: 'replacing', site, target: modules?.id }
  await writeJson(root,'.migration-journal.json',journal)
  try {
    for (const name of originals) await move(await owned(target,name),await owned(backup,name))
    let count = 0
    for (const name of incoming) { if (count++ === failAfter) throw new Error('injected failure'); await move(await owned(stage,name),await owned(target,name)) }
    await verify()
    journal.phase = 'committed'; await writeJson(root,'.migration-journal.json',journal)
    await recover(root)
    return backup
  } catch (error) { await recover(root); throw error }
}
/** List owned rollback directories by creation date, excluding the journal's active snapshot.
 * @param {string} root @returns {Promise<{path:string,createdAt:number}[]>}
 */
async function rollbackBackups(root) {
  const directory = await fs.realpath(root)
  const journal = await fs.readFile(await owned(directory, '.migration-journal.json'), 'utf8')
    .then(JSON.parse).catch(error => { if (error.code !== 'ENOENT') throw error })
  if (journal !== undefined && !/^[a-f0-9]{32}$/.test(journal?.id ?? '')) throw new Error('迁移恢复日志无效，无法管理回滚备份')
  const backups = []
  for (const entry of await fs.readdir(directory, { withFileTypes: true })) {
    const match = /^\.migration-backup-([a-f0-9]{32})$/.exec(entry.name)
    if (!match || !entry.isDirectory() || match[1] === journal?.id) continue
    const target = path.join(directory, entry.name)
    const stat = await fs.lstat(target).catch(error => { if (error.code === 'ENOENT') return null; throw error })
    if (!stat?.isDirectory() || stat.isSymbolicLink() || await fs.realpath(target) !== target) continue
    backups.push({ path: target, createdAt: stat.birthtimeMs > 0 ? stat.birthtimeMs : stat.mtimeMs })
  }
  return backups.sort((left, right) => right.createdAt - left.createdAt)
}

/** Remove expired rollback directories and report each failed removal.
 * @param {string} root @param {number} [now] @returns {Promise<{deleted:number,failed:string[]}>}
 */
async function cleanRollbackBackups(root, now = Date.now()) {
  const directory = await fs.realpath(root)
  const cutoff = now - 30 * 24 * 60 * 60 * 1000
  const result = { deleted: 0, failed: [] }
  for (const backup of await rollbackBackups(directory)) {
    if (backup.createdAt >= cutoff) continue
    try {
      const target = await owned(directory, path.basename(backup.path))
      if (await fs.realpath(target) !== target) throw new Error('回滚备份目录已变化')
      await fs.rm(target, { recursive: true, maxRetries: 3 })
      result.deleted++
    } catch (error) {
      result.failed.push(`${path.basename(backup.path)}：${error.message}`)
    }
  }
  return result
}

module.exports = { seal, inspect, open, owned, writeJson, recover, install, rollbackBackups, cleanRollbackBackups, BUSINESS }
