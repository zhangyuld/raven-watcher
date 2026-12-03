/** Interactive export runs in Electron so Windows safeStorage can decrypt the current user's keys. */
const { app, safeStorage, dialog } = require('electron')
const fs = require('node:fs/promises')
const path = require('node:path')
const { askPassword } = require('../desktop/migration-password.cjs')
const { seal, owned } = require('../desktop/data-package.cjs')
const { portableProcess } = require('../desktop/portable-process.cjs')
const root = path.resolve(__dirname,'..')
const source = app.commandLine.getSwitchValue('source-data')
const destination = app.commandLine.getSwitchValue('output-data')
if (!source || !destination) app.exit(1)
else {
  app.setName('Raven-Watcher'); app.setAppUserModelId('local.raven.watcher'); app.setPath('userData',path.resolve(source))
  if (!app.requestSingleInstanceLock()) {
    console.error('无法取得数据目录的独占锁。请从系统托盘退出渡鸦，并停止使用同一数据目录的开发进程。')
    app.exit(1)
  }
  else {
    // Hold the source profile's single-instance lock throughout export: no application may write it.
    app.on('window-all-closed',()=>{})
    app.whenReady().then(async () => {
      const password = await askPassword(true, true)
      if (password === null) throw new Error('cancelled')
      if (!await safeStorage.isAsyncEncryptionAvailable()) throw new Error('unavailable')
      const directory = path.dirname(path.resolve(destination))
      const snapshot = await owned(directory,'snapshot.zip')
      try {
        const result = await portableProcess(root,false,{action:'snapshot',source,output:snapshot})
        const encrypted = result.credentials
        if (!Object.keys(encrypted).length) {
          const legacy = await fs.readFile(path.join(source,'credential.bin')).catch(error => { if (error.code !== 'ENOENT') throw error; return null })
          if (legacy) encrypted.default = legacy.toString('base64')
        }
        const credentials = Object.create(null)
        for (const [id,value] of Object.entries(encrypted)) credentials[id] = (await safeStorage.decryptStringAsync(Buffer.from(value,'base64'))).result
        const version = JSON.parse(await fs.readFile(path.join(root,'package.json'),'utf8')).version
        const payload = seal(await fs.readFile(snapshot),credentials,password,version)
        await fs.writeFile(destination,payload,{flag:'wx',mode:0o600})
        console.log(JSON.stringify({event:'data-exported',files:result.files,bytes:result.bytes,keys:Object.keys(credentials).length}))
      } finally { await fs.rm(snapshot,{force:true}) }
    }).then(()=>app.exit(0)).catch(async (error) => {
      console.error(error.code === 'MIGRATION_PROMPT_FAILED' ? '迁移密码窗口加载失败，请在本机 Windows 桌面会话中重试。' : '个人数据导出未完成。')
      if (error.code === 'MIGRATION_PROMPT_FAILED') { app.exit(1); return }
      await dialog.showMessageBox({type:'error',message:'个人数据导出未完成',detail:'请先从托盘退出渡鸦，并检查数据目录、密钥能否正常解密和资料大小限制。原数据未被替换。',buttons:['关闭']})
      app.exit(1)
    })
  }
}
