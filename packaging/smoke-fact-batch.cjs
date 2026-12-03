/** Current-page fact selection and confirmed mutations against a disposable real desktop account. */
const {_electron:electron}=require('playwright')
const assert=require('node:assert/strict')
const path=require('node:path')
const root=path.resolve(__dirname,'..'),profile=path.join(root,'.cache',`fact-batch-${Date.now()}`)
let application
/** Use only the isolated account's authenticated API. */
async function api(page,route,body,method) {
 return page.evaluate(async({route,body,method})=>{const runtime=await window.desktop.getRuntime();const response=await fetch(runtime.baseUrl+route,{method:method||(body?'POST':'GET'),headers:{Authorization:'Bearer '+runtime.token,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});if(!response.ok)throw Error(await response.text());return response.json()},{route,body,method})
}
/** Wait for acknowledged refreshes before checking row count or interacting with selection. */
async function ready(page,count) {
 await page.waitForFunction(count=>{const rows=[...document.querySelectorAll('.cognition-workspace article')].filter(node=>node.getClientRects().length);const all=[...document.querySelectorAll('.fact-batch-toolbar input')].find(node=>node.getClientRects().length);return rows.length===count&&all&&(count===0||!all.disabled)},count)
}
/** Trigger a mutation through its explicit second confirmation. */
async function confirm(page,label) {
 await page.locator('.fact-batch-toolbar:visible').getByRole('button',{name:label,exact:true}).click()
 const dialog=page.getByRole('dialog',{name:label,exact:true})
 await dialog.waitFor();await dialog.getByRole('button',{name:'确认执行',exact:true}).click()
 await page.waitForFunction(()=>{const node=[...document.querySelectorAll('.fact-batch-toolbar input')].find(node=>node.getClientRects().length);return node&&!node.disabled})
}
/** Verify cancellation, page boundaries, errors, graph lifecycle and no off-page mutations. */
async function main() {
 try {
  application=await electron.launch({executablePath:require('electron'),args:['.',`--user-data-dir=${profile}`,'--test-hidden'],cwd:root,timeout:45000})
  const page=await application.firstWindow();await require('./test-account-login.cjs').ensureAccount(page)
  const errors=[];page.on('pageerror',error=>errors.push(error.message))
  await page.locator('.composer textarea').waitFor()
  const entities=[]
  for(let i=0;i<51;i++) {
   await api(page,'/cognition/memories',{category:'批量测试',key:`Memory-${i}`,content:`第${i}项`})
   entities.push(await api(page,'/cognition/entities',{name:`BatchEntity-${String(i).padStart(3,'0')}`,entity_type:'测试',aliases:[]}))
  }
  for(const index of [0,49]) await api(page,'/cognition/relations',{subject_id:entities[50].id,object_id:entities[index].id,predicate:'关联'})
  const mutations=[];page.on('request',request=>{if(request.url().endsWith('/cognition/facts/batch'))mutations.push(request.postDataJSON())})
  await page.getByRole('button',{name:'设置',exact:true}).click()
  await page.getByRole('tab',{name:'长期记忆',exact:true}).click();await ready(page,50)
  const toolbar=page.locator('.fact-batch-toolbar:visible'),rows=page.locator('.cognition-workspace article:visible')
  await rows.nth(0).locator('.fact-select').click();await rows.nth(1).locator('.fact-select').click()
  await toolbar.getByRole('button',{name:'批量删除',exact:true}).click()
  const cancel=page.getByRole('dialog',{name:'批量删除',exact:true});await cancel.getByText(/选中的 2 条/).waitFor();await cancel.getByRole('button',{name:'取消',exact:true}).click()
  assert.equal(mutations.length,0);assert.equal(await rows.locator('.fact-select input:checked').count(),2)
  await page.route('**/cognition/facts/batch',route=>route.fulfill({status:400,contentType:'application/json',body:JSON.stringify({detail:'模拟批量失败'})}))
  await confirm(page,'标记重要');await page.getByRole('alert').filter({hasText:'模拟批量失败'}).waitFor()
  assert.equal(await rows.locator('.fact-select input:checked').count(),2)
  await page.unroute('**/cognition/facts/batch');await confirm(page,'标记重要');await ready(page,50)
  const chosen=mutations.at(-1).identities;assert.equal(chosen.length,2)
  const memories=await api(page,'/cognition/memories?page_size=200')
  assert.equal(memories.items.filter(item=>item.quality?.pinned).length,2)
  await toolbar.getByText('全选本页',{exact:true}).click()
  const pager=page.locator('[aria-label="长期记忆分页"]');await pager.locator('.btn-next').click();await ready(page,1)
  assert.equal(await rows.locator('.fact-select input:checked').count(),0,'Selection must clear across pages')
  await toolbar.getByText('全选本页',{exact:true}).click();await confirm(page,'批量删除');await ready(page,50)
  assert.equal(mutations.at(-1).identities.length,1,'Deleting the last page cannot expand to the previous page')
  assert.equal((await api(page,'/cognition/memories')).total,50)
  await page.getByRole('tab',{name:'知识图谱',exact:true}).click()
  await page.locator('.graph-tabs').getByRole('tab',{name:'实体',exact:true}).click();await ready(page,50)
  await rows.nth(0).locator('.fact-select').click();await rows.nth(1).locator('.fact-select').click()
  await confirm(page,'设置长久保留');await ready(page,50)
  assert.equal((await api(page,'/cognition/entities?page_size=200')).items.filter(item=>item.retained).length,2)
  await rows.nth(0).locator('.fact-select').click()
  await page.locator('.graph-tabs').getByRole('tab',{name:'关系',exact:true}).click();await ready(page,2)
  assert.equal(await rows.locator('.fact-select input:checked').count(),0,'Changing graph tabs clears selection')
  await toolbar.getByText('全选本页',{exact:true}).click();await confirm(page,'设置长久保留');await ready(page,2)
  await toolbar.getByText('全选本页',{exact:true}).click();await confirm(page,'取消长久保留');await ready(page,2)
  assert.ok((await api(page,'/cognition/relations')).items.every(item=>!item.retained))
  await page.locator('.graph-tabs').getByRole('tab',{name:'实体',exact:true}).click();await ready(page,50)
  await toolbar.getByText('全选本页',{exact:true}).click()
  const search=page.getByPlaceholder('按关键词、名称、别名搜索',{exact:true}).filter({visible:true})
  await search.fill('BatchEntity-050')
  assert.equal(await rows.locator('.fact-select input:checked').count(),0,'Editing a filter clears selection before fetching')
  await search.press('Enter');await ready(page,1)
  await toolbar.getByText('全选本页',{exact:true}).click()
  await toolbar.getByRole('button',{name:'批量删除',exact:true}).click()
  const deletion=page.getByRole('dialog',{name:'批量删除',exact:true});await deletion.getByText(/同时删除关联关系/).waitFor()
  await deletion.getByRole('button',{name:'确认执行',exact:true}).click();await ready(page,0)
  assert.equal((await api(page,'/cognition/entities')).total,50)
  assert.equal((await api(page,'/cognition/relations')).total,0)
  const graph=await api(page,'/cognition/graph');assert.equal(graph.entities.length,50);assert.equal(graph.relations.length,0)
  assert.deepEqual(errors,[])
  console.log('Fact batches passed: current-page selection, confirmation/cancel, failure preservation, importance, retention/release, page/tab/filter clearing, tail-page deletion and relationship cascade.')
 }finally{if(application)await application.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
