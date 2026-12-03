/** Local account identities; business data stays in a separate workspace per account. */
const fs = require('node:fs/promises')
const path = require('node:path')
const { randomBytes, scryptSync, timingSafeEqual } = require('node:crypto')
const { owned } = require('./data-package.cjs')

/** @typedef {{id:string,username:string,name:string,admin:boolean,salt:string,hash:string,revision:string}} Account */
/** @param {Account} account @returns {object} */
function publicAccount(account) { return { id: account.id, username: account.username, name: account.name, admin: account.admin, moderationEnabled: account.moderationEnabled ?? !account.admin } }
/** @param {string} password @returns {{salt:string,hash:string}} */
function passwordHash(password) {
  if (typeof password !== 'string' || password.length < 6 || password.length > 12) throw new Error('密码需为6–12个字符')
  const salt = randomBytes(16).toString('hex')
  return { salt, hash: scryptSync(password, salt, 32).toString('hex') }
}

/** Validate a registry before using its account IDs for workspace paths. @param {unknown} value */
function validateRegistry(value) {
  if (value?.version !== 1 || !/^[a-f0-9]{64}$/.test(value.binding) || !Array.isArray(value.accounts) || !value.accounts.length || !value.accounts.some(a => a?.id === 'legacy' && a.admin)) throw new Error('账户文件损坏，请从备份恢复，不能重新认领数据')
  const names = new Set(), ids = new Set()
  for (const account of value.accounts) {
    if (account?.moderationEnabled !== undefined && typeof account.moderationEnabled !== 'boolean') throw new Error('账户内容校验设置无效，请恢复备份')
    if (typeof account?.admin !== 'boolean' || typeof account.name !== 'string' || !/^(legacy|[a-f0-9]{32})$/.test(account.id) || !/^[A-Za-z0-9_]{3,32}$/.test(account.username) || names.has(account.username.toLowerCase()) || ids.has(account.id) || !/^[a-f0-9]{32}$/.test(account.salt) || !/^[a-f0-9]{64}$/.test(account.hash) || !/^[a-f0-9]{32}$/.test(account.revision)) throw new Error('账户记录无效，请恢复备份')
    names.add(account.username.toLowerCase()); ids.add(account.id)
  }
  return value
}
/** @param {{directory:string,backup:()=>Promise<void>}} options @returns {object} */
function createAccounts({ directory, backup }) {
  const file = path.join(directory, 'accounts.json')
  let data = { version: 1, binding: randomBytes(32).toString('hex'), accounts: [] }, pending = Promise.resolve()
  /** Serialize registry changes and publish only complete on-disk replacements. @param {()=>Promise<unknown>} action @returns {Promise<unknown>} */
  function serial(action) { const work = pending.catch(() => {}).then(action); pending = work; return work }
  /** @param {object} next @returns {Promise<void>} */
  async function save(next) { await fs.writeFile(file + '.tmp', JSON.stringify(next), { mode: 0o600 }); await fs.rename(file + '.tmp', file); data = next }
  /** Reject a damaged registry rather than allowing existing data to be claimed again. @returns {Promise<void>} */
  async function start() {
    let raw
    try { raw = await fs.readFile(file, 'utf8') } catch (error) { if (error.code === 'ENOENT') return; throw error }
    let value
    try { value = JSON.parse(raw) } catch { throw new Error('账户文件损坏，请从备份恢复，不能重新认领数据') }
    validateRegistry(value)
    // A crash before the registry commit leaves the account registered and its workspace staged.
    for (const { id } of value.accounts) {
      if (id === 'legacy') continue
      const staged = await owned(directory, '.account-archive-' + id)
      const exists = await fs.lstat(staged).catch(error => { if (error.code === 'ENOENT') return null; throw error })
      if (!exists) continue
      const parent = await owned(directory, 'accounts')
      const source = await owned(parent, id)
      const current = await fs.lstat(source).catch(error => { if (error.code === 'ENOENT') return null; throw error })
      if (current || !exists.isDirectory()) throw new Error('账户数据归档冲突，请先检查账户目录')
      await fs.mkdir(parent, { recursive: true })
      await fs.rename(staged, source)
    }
    data = value
  }
  /** @param {string} id @returns {Account} */
  function find(id) { const a = data.accounts.find(item => item.id === id); if (!a) throw new Error('账户不存在'); return a }
  /** @param {string} username @param {string} password @returns {Account|null} */
  function authenticate(username, password) {
    if (typeof username !== 'string' || typeof password !== 'string' || password.length > 1024) return null
    const a = data.accounts.find(item => item.username.toLowerCase() === username.trim().toLowerCase())
    const hash = scryptSync(password, a?.salt || 'unregistered-account', 32)
    return a && timingSafeEqual(hash, Buffer.from(a.hash, 'hex')) ? a : null
  }
  /** @param {{username:string,password:string,name?:string,moderationEnabled?:boolean}} input @returns {Promise<object>} */
  function create(input) { return serial(async () => {
    const first = data.accounts.length === 0, username = first ? 'ravenAdmin' : String(input.username || '').trim()
    if (!/^[A-Za-z0-9_]{3,32}$/.test(username)) throw new Error('用户名为3–32位字母、数字或下划线')
    if (data.accounts.some(a => a.username.toLowerCase() === username.toLowerCase())) throw new Error('用户名已存在')
    if (input.moderationEnabled !== undefined && typeof input.moderationEnabled !== 'boolean') throw new Error('内容校验开关无效')
    const credential = passwordHash(input.password)
    if (first) await backup()
    const a = { id: first ? 'legacy' : randomBytes(16).toString('hex'), username, name: String(input.name ?? '').trim().slice(0, 80) || username, admin: first, ...credential, revision: randomBytes(16).toString('hex') }
    if (!first) a.moderationEnabled = input.moderationEnabled ?? true
    await save({ ...data, accounts: [...data.accounts, a] })
    return publicAccount(a)
  }) }
  /** @param {string} id @param {{name:string,currentPassword?:string,password?:string}} input @returns {Promise<object>} */
  function update(id, input) { return serial(async () => {
    const old = find(id), next = { ...old, name: String(input.name || old.username).trim().slice(0, 80) }
    if (input.password) {
      if (!authenticate(old.username, input.currentPassword)) throw new Error('当前密码错误')
      Object.assign(next, passwordHash(input.password), { revision: randomBytes(16).toString('hex') })
    }
    await save({ ...data, accounts: data.accounts.map(a => a.id === id ? next : a) })
    return publicAccount(next)
  }) }
  /** @param {string} actorId @param {string} id @param {string} name */
  function rename(actorId, id, name) { return serial(async () => {
    if (!find(actorId).admin) throw new Error('仅管理员可编辑账户昵称')
    if (typeof name !== 'string' || !name.trim() || name.trim().length > 80) throw new Error('昵称须为 1–80 个字符')
    const next = { ...find(id), name: name.trim() }
    await save({ ...data, accounts: data.accounts.map(account => account.id === id ? next : account) })
    return publicAccount(next)
  }) }
  /** Save policy changes only for an authenticated administrator. */
  function setModeration(actorId, id, enabled) { return serial(async () => {
    if (!find(actorId).admin) throw new Error('仅管理员可修改内容校验设置')
    if (typeof enabled !== 'boolean') throw new Error('内容校验开关无效')
    const next = { ...find(id), moderationEnabled: enabled }
    await save({ ...data, accounts: data.accounts.map(account => account.id === id ? next : account) })
    return publicAccount(next)
  }) }
  /** Remove an account and archive or erase its isolated workspace after stopping its service. */
  function remove(actorId, id, eraseData, stop) { return serial(async () => {
    if (!find(actorId).admin || actorId === id || id === 'legacy') throw new Error('无权删除此账户')
    const account = find(id)
    if (typeof eraseData !== 'boolean') throw new Error('请选择是否删除账户数据')
    const parent = await owned(directory, 'accounts')
    const source = await owned(parent, account.id)
    const archive = await owned(directory, '.account-archive-' + account.id)
    await stop(id)
    let moved = false
    try {
      const info = await fs.lstat(source).catch(error => { if (error.code === 'ENOENT') return null; throw error })
      if (info) {
        if (!info.isDirectory() || info.isSymbolicLink()) throw new Error('账户数据目录无效')
        if (await fs.lstat(archive).catch(error => { if (error.code === 'ENOENT') return null; throw error })) throw new Error('账户归档目录已存在')
        await fs.rename(source, archive)
        moved = true
      }
      await save({ ...data, accounts: data.accounts.filter(item => item.id !== id) })
    } catch (error) {
      if (moved) await fs.rename(archive, source)
      throw error
    }
    if (moved && eraseData) {
      try {
        const resolved = await fs.realpath(archive)
        if (path.dirname(resolved) !== await fs.realpath(directory) || path.basename(resolved) !== '.account-archive-' + account.id) throw new Error('账户目录越界')
        await fs.rm(resolved, { recursive: true, force: true, maxRetries: 4 })
      } catch { return { dataRemoved: false, archive, cleanupFailed: true } }
    }
    return { dataRemoved: eraseData, archive: moved && !eraseData ? archive : null, cleanupFailed: false }
  }) }
  /** @param {{accountId?:string,accountRevision?:string}} session @returns {boolean} */
  function valid(session) { return !!session && data.accounts.some(a => a.id === session.accountId && a.revision === session.accountRevision) }
  /** @param {string} id @returns {string} */
  function workspace(id) { find(id); return id === 'legacy' ? directory : path.join(directory, 'accounts', id) }
  return { start, create, update, rename, setModeration, remove, authenticate, valid, find, workspace, public: id => publicAccount(find(id)), list: () => data.accounts.map(publicAccount), ready: () => data.accounts.length > 0, binding: () => data.binding }
}
module.exports = { createAccounts, validateRegistry }
