/** Isolated Electron fixture; only synthetic credentials are ever created by this entry point. */
const { app, BrowserWindow, safeStorage, dialog } = require('electron')
const { spawnSync } = require('node:child_process')
const fs = require('node:fs/promises')
const path = require('node:path')
const { importBundledData } = require('../desktop/bundled-data.cjs')
const { portableProcess } = require('../desktop/portable-process.cjs')
const root = path.resolve(__dirname,'..'), profile = app.commandLine.getSwitchValue('user-data-dir')
app.setName('Raven-Watcher');app.setAppUserModelId('local.raven.watcher');app.setPath('userData',profile)
/** Fixed SQLite operation using a private subprocess pipe, never a secret command argument. */
function database(action, value) {
  const code = "import sys,json,sqlite3; v=json.load(sys.stdin); c=sqlite3.connect(v['path']); a=v['action']; print(json.dumps(c.execute(\"SELECT value FROM documents WHERE id='credentials'\").fetchone()[0]) if a=='read' else 'null'); c.execute(\"INSERT OR REPLACE INTO documents VALUES ('credentials',?)\",(json.dumps({'default':v['value']}),)) if a=='write' else None; c.commit(); c.close()"
  const result = spawnSync(path.join(root,'.venv/Scripts/python.exe'),['-c',code],{windowsHide:true,input:JSON.stringify({path:path.join(profile,'raven-watcher.sqlite3'),action,value}),encoding:'utf8'})
  if (result.status) throw new Error('fixture database failed')
  return JSON.parse(result.stdout)
}
app.whenReady().then(async () => {
  if (app.commandLine.hasSwitch('initialize')) {
    database('write',(await safeStorage.encryptStringAsync('synthetic-key-to-migrate')).toString('base64')); app.quit(); return
  }
  globalThis.fixtureWindow = new BrowserWindow({show:false})
  await globalThis.fixtureWindow.loadURL('about:blank')
  globalThis.fixture = {result:null, dialogs:0, choice:0}
  dialog.showMessageBox = async options => { globalThis.fixture.dialogs++; return {response: options.type === 'info' ? 0 : globalThis.fixture.choice} }
  globalThis.beginImport = async force => {
    globalThis.fixture.result = null
    try { await importBundledData(profile,app.commandLine.getSwitchValue('fixture-resources'),true,force,(_resources,_packaged,value)=>portableProcess(root,false,value)); globalThis.fixture.result='done' }
    catch { globalThis.fixture.result='failed' }
  }
  globalThis.verifyKey = async () => {
    const encrypted = JSON.parse(database('read')).default
    return (await safeStorage.decryptStringAsync(Buffer.from(encrypted,'base64'))).result === 'synthetic-key-to-migrate'
  }
})
