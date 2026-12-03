/** Restore credentials across user-data directories without replacing an initialized encryption context. */
const { app, safeStorage } = require('electron')
const fs = require('node:fs/promises')
const sync = require('node:fs')
const path = require('node:path')
const os = require('node:os')
const { spawn } = require('node:child_process')
const net = require('node:net')
const { randomBytes } = require('node:crypto')

/** Copy only cryptography preferences before Electron initializes a fresh profile. @param {string} destination @param {string[]} sources */
function prepareEncryptionContext(destination, sources) {
  const target = path.join(destination, 'Local State')
  if (sync.existsSync(target)) return
  for (const source of sources) {
    if (!sync.existsSync(path.join(source, 'workbench.sqlite3'))) continue
    try {
      const preferences = JSON.parse(sync.readFileSync(path.join(source, 'Local State'), 'utf8'))
      if (!preferences.os_crypt?.encrypted_key) continue
      sync.mkdirSync(destination, { recursive: true })
      sync.writeFileSync(target, JSON.stringify({ os_crypt: preferences.os_crypt }), { flag: 'wx' })
      return
    } catch { /* Missing or conflicting context is handled by non-destructive recovery after startup. */ }
  }
}

/** Attempt one historical context in a temporary profile, never logging or writing plaintext. @param {string} source @param {Record<string,string>} ciphertexts @returns {Promise<Record<string,string>>} */
async function recoverContext(source, ciphertexts) {
  const preferences = JSON.parse(await fs.readFile(path.join(source, 'Local State'), 'utf8'))
  if (!preferences.os_crypt?.encrypted_key) return {}
  const temporary = await fs.mkdtemp(path.join(os.tmpdir(), 'raven-credential-'))
  let child
  let socket
  const server = net.createServer()
  const channel = process.platform === 'win32' ? `\\\\.\\pipe\\raven-credential-${randomBytes(24).toString('hex')}` : path.join(temporary, 'recovery.sock')
  try {
    await fs.writeFile(path.join(temporary, 'Local State'), JSON.stringify({ os_crypt: preferences.os_crypt }), { flag: 'wx' })
    await new Promise((resolve, reject) => { server.once('error', reject); server.listen(channel, resolve) })
    return await new Promise((resolve, reject) => {
      let output = '', exceeded = false
      const timer = setTimeout(() => { child.kill(); reject(new Error('恢复进程超时')) }, 20000)
      server.once('connection', connection => {
        socket = connection
        server.close()
        socket.setEncoding('utf8')
        socket.on('error', () => { clearTimeout(timer); reject(new Error('恢复通道不可用')) })
        socket.on('data', chunk => { output += chunk; if (output.length > 512000) { exceeded = true; child.kill() } })
        socket.on('end', () => {
          clearTimeout(timer)
          if (exceeded) { reject(new Error('恢复响应过大')); return }
          try { resolve(JSON.parse(output)) } catch { reject(new Error('恢复响应无效')) }
        })
        socket.write(JSON.stringify(ciphertexts) + '\n')
      })
      child = spawn(process.execPath, [...(!app.isPackaged ? [app.getAppPath()] : []), '--credential-recovery-worker', `--user-data-dir=${temporary}`, `--credential-recovery-channel=${channel}`], {
        windowsHide: true, stdio: 'ignore', env: Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('AGENT_') && key !== 'ELECTRON_RUN_AS_NODE')),
      })
      child.once('error', error => { clearTimeout(timer); reject(error) })
      child.once('close', code => {
        if (code !== 0 || exceeded || !output) { clearTimeout(timer); reject(new Error('历史密钥恢复不可用')) }
      })
    })
  } finally {
    socket?.destroy()
    if (server.listening) await new Promise(resolve => server.close(resolve))
    if (child && child.exitCode === null && child.signalCode === null) { const closed = new Promise(resolve => child.once('close', resolve)); child.kill(); await closed }
    await fs.rm(temporary, { recursive: true, force: true, maxRetries: 3 }).catch(() => {})
  }
}

/** Restore profiles independently; failure never deletes ciphertext or blocks the window. @param {{directory:string,sources:string[],request:Function,save:Function}} options @returns {Promise<Record<string,string>>} */
async function restoreCredentials({ directory, sources, request, save }) {
  const warnings = {}
  const settings = await request('/settings')
  const profiles = new Map(settings.connections.map(profile => [profile.id, profile]))
  const encrypted = await request('/session/credentials')
  let legacy = false
  if (!Object.keys(encrypted).length && profiles.has('default')) {
    try { encrypted.default = (await fs.readFile(path.join(directory, 'credential.bin'))).toString('base64'); legacy = true }
    catch (error) { if (error.code !== 'ENOENT') warnings.default = '旧密钥文件无法读取，请重新填写并保存 API Key。' }
  }
  const pending = {}
  for (const [id, value] of Object.entries(encrypted)) {
    if (!profiles.has(id)) continue
    try {
      if (!await safeStorage.isAsyncEncryptionAvailable()) throw new Error('unavailable')
      const decrypted = await safeStorage.decryptStringAsync(Buffer.from(value, 'base64'))
      if (legacy || decrypted.shouldReEncrypt) await save({ connection: profiles.get(id), apiKey: decrypted.result })
      else await request('/session/credential', { connection_id: id, api_key: decrypted.result })
    } catch { pending[id] = value }
  }
  for (const source of sources) {
    if (!Object.keys(pending).length) break
    try {
      const recovered = await recoverContext(source, pending)
      for (const [id, plaintext] of Object.entries(recovered)) {
        if (!pending[id] || typeof plaintext !== 'string' || !plaintext.trim() || plaintext.length > 4096) continue
        try { await save({ connection: profiles.get(id), apiKey: plaintext }); delete pending[id] }
        catch { /* Preserve pending and its original ciphertext if re-encryption fails. */ }
      }
    } catch { /* Try the next trusted historical profile, then show an actionable warning. */ }
  }
  for (const id of Object.keys(pending)) warnings[id] = '已保存的 API Key 暂时无法解密。原密文已保留，请重新填写并保存此连接的 API Key。'
  return warnings
}
module.exports = { prepareEncryptionContext, restoreCredentials }
