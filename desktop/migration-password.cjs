/** Ephemeral, sandboxed password prompt shared by export and first-launch import. */
const { BrowserWindow, ipcMain } = require('electron')
const path = require('node:path')
const { randomBytes } = require('node:crypto')
/** Prompt for a password kept only in memory. @param {boolean} confirm Require confirmation on export. @param {boolean} foreground Bring the export prompt to the foreground. @returns {Promise<string | null>} */
function askPassword(confirm = false, foreground = false) {
  return new Promise((resolve, reject) => {
    const window = new BrowserWindow({ width: 460, height: 420, resizable: false, title: confirm ? '设置迁移密码' : '输入迁移密码', autoHideMenuBar: true, webPreferences: { preload: path.join(__dirname,'migration-password-preload.cjs'), sandbox: true, contextIsolation: true, nodeIntegration: false, partition: `migration-${randomBytes(12).toString('hex')}`, additionalArguments: confirm ? ['--migration-confirm'] : [] } })
    let value = null
    const channel = `migration-password:${window.webContents.id}`
    ipcMain.handle(channel, (event, password) => {
      if (event.sender !== window.webContents || event.senderFrame !== window.webContents.mainFrame || typeof password !== 'string' || password.length < 12 || password.length > 1024) throw new Error('迁移密码无效')
      value = password; window.close()
    })
    // The preload derives its own channel from this id, never from untrusted page content.
    window.webContents.on('dom-ready', () => window.webContents.send('migration-password:channel', channel))
    window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
    window.webContents.on('will-navigate', event => event.preventDefault())
    window.once('closed', () => { ipcMain.removeHandler(channel); resolve(value) })
    window.loadFile(path.join(__dirname,'migration-password.html')).then(() => {
      if (foreground && !window.isDestroyed()) {
        window.show()
        window.moveTop()
        window.focus()
      }
    }).catch(() => {
      const error = new Error('迁移密码窗口加载失败')
      error.code = 'MIGRATION_PROMPT_FAILED'
      reject(error)
      if (!window.isDestroyed()) window.destroy()
    })
  })
}
module.exports = { askPassword }
