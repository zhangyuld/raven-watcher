/** First-launch personal snapshot import, before Python or any business database is opened. */
const { app, dialog, safeStorage } = require('electron')
const fs = require('node:fs/promises')
const path = require('node:path')
const { randomBytes } = require('node:crypto')
const data = require('./data-package.cjs')
const { askPassword } = require('./migration-password.cjs')
const { portableProcess } = require('./portable-process.cjs')
/** Skip remembered choices; replacement preserves the local encryption context. @param {string} root @param {string} resources @param {boolean} packaged @param {boolean} force @param {typeof portableProcess} processData @returns {Promise<void>} */
async function importBundledData(root, resources, packaged, force = false, processData = portableProcess) {
  await fs.mkdir(root,{recursive:true})
  await data.recover(root)
  if (!packaged) return
  const file = path.join(resources,'migration','seed.raven')
  const info = await fs.stat(file).catch(() => null)
  if (!info) return
  if (info.size > 258 * 1024 * 1024) throw new Error('随包迁移数据过大')
  const buffer = await fs.readFile(file), { metadata } = data.inspect(buffer)
  const decision = await fs.readFile(path.join(root,'.data-import-state.json'),'utf8').then(JSON.parse).catch(()=>null)
  if (!force && decision?.id === metadata.id) return
  const existing = await fs.stat(path.join(root,'raven-watcher.sqlite3')).catch(()=>null)
  const answer = await dialog.showMessageBox({ type: existing ? 'warning' : 'question', title: '导入随包数据', message: existing ? '检测到本地业务数据，是否用包内快照覆盖？' : '安装包携带个人数据，是否导入？', detail: `数据时间：${metadata.created_at}\n来源版本：${metadata.version}\n${existing ? '覆盖前会完整备份，以包内数据为准，不合并记录。' : '将导入对话、附件、知识库、记忆、图谱、工具和模型密钥。'}`, buttons: [existing ? '覆盖导入' : '导入包内数据','保留本地数据'], defaultId: 1, cancelId: 1 })
  if (answer.response !== 0) { await data.writeJson(root,'.data-import-state.json',{id:metadata.id,decision:'kept',at:new Date().toISOString()}); return }
  let payload
  while (!payload) {
    const password = await askPassword()
    if (password === null) return
    try { payload = data.open(buffer,password,app.getVersion()) }
    catch (error) { const result = await dialog.showMessageBox({type:'error',message:error.message,buttons:['重新输入','取消'],cancelId:1}); if (result.response !== 0) return }
  }
  if (!await safeStorage.isAsyncEncryptionAvailable()) throw new Error('系统安全存储不可用，未覆盖本地数据')
  const credentials = Object.create(null)
  for (const [id,value] of Object.entries(payload.credentials)) credentials[id] = (await safeStorage.encryptStringAsync(value)).toString('base64')
  const transaction = randomBytes(16).toString('hex')
  const stage = await data.owned(root,`.migration-stage-${transaction}`), archive = await data.owned(root,`.migration-archive-${transaction}.zip`)
  try {
    await fs.writeFile(archive,payload.zip,{flag:'wx',mode:0o600})
    await processData(resources,packaged,{action:'stage',archive,destination:stage,final_root:root,credentials})
    const backup = await data.install(root,stage,transaction,-1,metadata.id)
    await dialog.showMessageBox({type:'info',message:'随包数据导入完成',detail:`原本地业务数据备份：${backup}`,buttons:['继续']})
  } finally {
    await fs.rm(await data.owned(root,path.basename(archive)),{force:true})
    await fs.rm(await data.owned(root,path.basename(stage)),{recursive:true,force:true})
  }
}
module.exports = { importBundledData }
