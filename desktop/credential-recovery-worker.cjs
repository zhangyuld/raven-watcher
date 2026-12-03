/** Isolated Electron context; plaintext travels only through the parent's private local pipe. */
const { app, safeStorage } = require('electron')
const path = require('node:path')
const net = require('node:net')

/** Start before any normal app initialization or single-instance lock. */
function run() {
  const channel = app.commandLine.getSwitchValue('credential-recovery-channel')
  app.setName('Raven-Watcher')
  app.setAppUserModelId('local.raven.watcher')
  const profile = app.commandLine.getSwitchValue('user-data-dir')
  if (!profile || !channel) { app.exit(1); return }
  app.setPath('userData', path.resolve(profile))
  app.whenReady().then(() => {
    const socket = net.createConnection(channel)
    let payload = '', received = false
    socket.setEncoding('utf8')
    socket.on('error', () => app.exit(1))
    socket.on('data', async chunk => {
    if (received) return
    payload += chunk
    if (payload.length > 512000) { app.exit(1); return }
    if (!payload.endsWith('\n')) return
    received = true
    try {
      const input = JSON.parse(payload)
      if (!await safeStorage.isAsyncEncryptionAvailable()) throw new Error('unavailable')
      const recovered = {}
      for (const [id, ciphertext] of Object.entries(input)) {
        try {
          const value = await safeStorage.decryptStringAsync(Buffer.from(ciphertext, 'base64'))
          if (typeof value.result === 'string' && value.result.trim() && value.result.length <= 4096) recovered[id] = value.result
        } catch { /* Preserve failed ciphertext in the owning profile. */ }
      }
      socket.end(JSON.stringify(recovered), () => app.exit(0))
    } catch { app.exit(1) }
    })
  }).catch(() => app.exit(1))
}
module.exports = { run }
