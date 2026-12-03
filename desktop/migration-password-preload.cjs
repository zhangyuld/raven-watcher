/** Narrow bridge; no generic IPC or filesystem access reaches the password form. */
const { contextBridge, ipcRenderer } = require('electron')
let channel
ipcRenderer.on('migration-password:channel', (_event, value) => { channel = value })
contextBridge.exposeInMainWorld('migrationPassword', { confirm: process.argv.includes('--migration-confirm'), submit: value => { if (!channel) throw new Error('窗口尚未就绪'); return ipcRenderer.invoke(channel, value) } })
