/** Fixed-duration browser sessions; persist token hashes rather than usable cookie values. */
const fs = require('node:fs/promises')
const path = require('node:path')
const { randomBytes, createHash } = require('node:crypto')

const SESSION_SECONDS = 24 * 3600
const SESSION_LIMIT = 32
/** @typedef {{csrf:string,expires:number,accountId?:string,accountRevision?:string}} RemoteSession */
/** @param {string} token @returns {string} */
function tokenHash(token) { return createHash('sha256').update(token).digest('hex') }

/** @param {{directory:string,now?:()=>number}} options @returns {{restore:(binding:string)=>Promise<void>,issue:(principal?:{accountId:string,accountRevision:string})=>Promise<{token:string,session:RemoteSession}>,get:(token:string)=>RemoteSession|undefined,revoke:(token:string)=>Promise<void>,reset:(binding:string)=>Promise<void>,flush:()=>Promise<void>}} */
function createRemoteSessions({ directory, now = Date.now }) {
  const file = path.join(directory, 'remote-sessions.json')
  /** @type {Map<string,RemoteSession>} */
  const records = new Map()
  let binding = '', pending = Promise.resolve()

  /** Remove expired entries without extending any session's original deadline. @returns {void} */
  function prune() { for (const [key, value] of records) if (value.expires <= now()) records.delete(key) }
  /** Serialize durable mutations so a concurrent login cannot undo a logout. @param {()=>void} action @returns {Promise<void>} */
  function save(action) {
    const work = pending.catch(() => {}).then(async () => {
      action(); prune()
      const value = JSON.stringify({ version: 1, binding, records: [...records].map(([hash, session]) => ({ hash, ...session })) })
      await fs.writeFile(file + '.tmp', value, { mode: 0o600 })
      await fs.rename(file + '.tmp', file)
    })
    pending = work
    return work
  }
  /** Restore only bounded, unexpired records tied to the current access-password hash. @param {string} currentBinding @returns {Promise<void>} */
  async function restore(currentBinding) {
    await pending.catch(() => {})
    binding = currentBinding; records.clear()
    if (!/^[a-f0-9]{64}$/.test(binding)) return
    try {
      const raw = await fs.readFile(file, 'utf8')
      if (raw.length > 32768) return
      const value = JSON.parse(raw), stamp = now()
      if (value.version !== 1 || value.binding !== binding || !Array.isArray(value.records) || value.records.length > SESSION_LIMIT) return
      for (const item of value.records) {
        if (item && typeof item.hash === 'string' && typeof item.csrf === 'string' && /^[a-f0-9]{64}$/.test(item.hash) && /^[a-f0-9]{64}$/.test(item.csrf) && Number.isSafeInteger(item.expires) && item.expires > stamp && item.expires <= stamp + SESSION_SECONDS * 1000) {
          records.set(item.hash, { csrf: item.csrf, expires: item.expires, ...(typeof item.accountId === 'string' && typeof item.accountRevision === 'string' ? {accountId:item.accountId,accountRevision:item.accountRevision} : {}) })
        }
      }
    } catch { /* Missing or corrupt session files require a fresh login, never a password reset. */ }
  }
  /** Save a fresh fixed 24-hour session before returning its cookie to the caller. @param {{accountId:string,accountRevision:string}} [principal] @returns {Promise<{token:string,session:RemoteSession}>} */
  async function issue(principal) {
    const token = randomBytes(32).toString('hex')
    const session = { csrf: randomBytes(32).toString('hex'), expires: now() + SESSION_SECONDS * 1000, ...principal }
    await save(() => {
      prune()
      if (records.size >= SESSION_LIMIT) records.delete(records.keys().next().value)
      records.set(tokenHash(token), session)
    })
    return { token, session }
  }
  /** Check the original absolute expiry; polling and SSE do not renew login duration. @param {string} token @returns {RemoteSession|undefined} */
  function get(token) {
    if (!/^[a-f0-9]{64}$/.test(token)) return undefined
    const key = tokenHash(token), session = records.get(key)
    if (session?.expires > now()) return session
    records.delete(key)
    return undefined
  }
  /** Persist an explicit logout before acknowledging success. @param {string} token @returns {Promise<void>} */
  function revoke(token) { return save(() => { records.delete(tokenHash(token)) }) }
  /** Invalidate every device when the password changes or access is disabled. @param {string} currentBinding @returns {Promise<void>} */
  function reset(currentBinding) { return save(() => { binding = currentBinding; records.clear() }) }
  /** Drain outstanding writes without revoking sessions during a normal shutdown. @returns {Promise<void>} */
  async function flush() { await pending.catch(() => {}) }
  return { restore, issue, get, revoke, reset, flush }
}

module.exports = { createRemoteSessions, SESSION_SECONDS }
