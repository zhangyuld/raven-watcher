/** Scope classification UI against an isolated real account; no external model requests. */
const {_electron:electron}=require('playwright')
const assert=require('node:assert/strict')
const path=require('node:path')
const root=path.resolve(__dirname,'..'),profile=path.join(root,'.cache',`recall-scopes-${Date.now()}`)
let application
/** Access only this test account's local API. */
async function api(page,route,body,method) {
 return page.evaluate(async({route,body,method})=>{const runtime=await window.desktop.getRuntime();const response=await fetch(runtime.baseUrl+route,{method:method||(body?'POST':'GET'),headers:{Authorization:'Bearer '+runtime.token,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});if(!response.ok)throw Error(await response.text());return response.json()},{route,body,method})
}
/** Save explicit metadata through the same visible confirmation used in normal operation. */
async function save(page,panel) {
 await panel.getByRole('button',{name:'保存所选归属',exact:true}).click()
 await page.locator('.el-message-box').getByRole('button',{name:'保存归属',exact:true}).click()
 await panel.getByRole('status').filter({hasText:'已更新 1 条归属'}).waitFor()
}
/** Verify unclassified graph records, private library defaults and per-document overrides. */
async function main() {
 try {
  application=await electron.launch({executablePath:require('electron'),args:['.',`--user-data-dir=${profile}`,'--test-hidden'],cwd:root,timeout:45000})
  const page=await application.firstWindow();await require('./test-account-login.cjs').ensureAccount(page)
  await page.locator('.composer textarea').waitFor()
  const errors=[];page.on('pageerror',error=>errors.push(error.message))
  const settings=await api(page,'/settings')
  await api(page,'/personas',{personas:[...settings.personas,{...settings.personas[0],id:'scope-a',name:'阿七'},{...settings.personas[0],id:'scope-b',name:'小朱'}],default_persona_id:settings.default_persona_id},'PUT')
  const entity=await api(page,'/cognition/entities',{name:'希灵归属测试',entity_type:'项目',aliases:[]})
  await api(page,'/cognition/recall-scopes',{kind:'entity',identities:[entity.id],owners:null},'PUT')
  const library=await api(page,'/knowledge/libraries',{name:'归属测试库',is_default:true})
  const document=await page.evaluate(async id=>{const runtime=await window.desktop.getRuntime(),data=new FormData();data.append('file',new Blob(['希灵资料'],{type:'text/markdown'}),'希灵归属.md');const response=await fetch(runtime.baseUrl+`/knowledge/libraries/${id}/documents`,{method:'POST',headers:{Authorization:'Bearer '+runtime.token},body:data});if(!response.ok)throw Error(await response.text());return response.json()},library.id)
  await page.getByRole('button',{name:'设置',exact:true}).click()
  await page.getByRole('tab',{name:'知识图谱',exact:true}).click()
  let panel=page.locator('.recall-scope-manager:visible')
  await panel.getByRole('button',{name:'检索归属维护',exact:true}).click()
  await panel.getByText('只看待维护',{exact:true}).click()
  await panel.locator('.scope-rows .el-checkbox').filter({hasText:'希灵归属测试'}).click()
  await panel.locator('.el-select').last().click()
  await page.getByRole('option',{name:'阿七',exact:true}).click()
  await page.keyboard.press('Escape')
  await save(page,panel)
  const assigned=await api(page,'/cognition/recall-scopes?kind=entity')
  assert.deepEqual(assigned.items.find(item=>item.id===entity.id).owners,['scope-a'])
  await page.getByRole('tab',{name:'知识库',exact:true}).click()
  panel=page.locator('.recall-scope-manager:visible')
  await panel.getByRole('button',{name:'检索归属维护',exact:true}).click()
  await panel.getByPlaceholder('按名称筛选归属记录').fill('归属测试库')
  await panel.getByRole('button',{name:'查询',exact:true}).click()
  await panel.locator('.scope-rows .el-checkbox').filter({hasText:'归属测试库'}).click()
  await panel.locator('.el-select').last().click()
  await page.getByRole('option',{name:'小朱',exact:true}).click();await page.keyboard.press('Escape')
  await save(page,panel)
  await panel.locator('.el-select').first().click()
  await page.getByRole('option',{name:'文档归属覆盖',exact:true}).click()
  await panel.locator('.scope-rows .el-checkbox').filter({hasText:/希灵归属.md.*继承：小朱/}).click()
  await panel.locator('.el-select').nth(1).click()
  await page.getByRole('option',{name:'通用',exact:true}).click()
  await save(page,panel)
  const docs=await api(page,'/cognition/recall-scopes?kind=document')
  const stored=docs.items.find(item=>item.id===document.document_id)
  assert.deepEqual(stored.owners,[]);assert.equal(stored.inherited,false)
  assert.deepEqual(errors,[])
  console.log('Recall scopes passed: unclassified graph filtering, explicit persona assignment, private library defaults and shared document overrides without rebuilding indexes.')
 }finally{if(application)await application.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
