/** Verify real desktop and narrow settings geometry with an isolated Electron profile. */
const {_electron:electron}=require('playwright')
const assert=require('node:assert/strict')
const path=require('node:path')
const root=path.resolve(__dirname,'..'),profile=path.join(root,'.cache',`settings-inline-${Date.now()}`)
let application
/** Wait for current data loads and protected writes before changing settings tabs. */
async function tab(page,name) {
 await page.getByRole('tab',{name,exact:true}).click()
 await page.waitForFunction(name=>{const selected=document.querySelector('.settings-tabs > .el-tabs__header [role=tab][aria-selected=true]');return selected?.textContent.trim()===name&&document.getElementById(selected.getAttribute('aria-controls'))?.getClientRects().length},name)
 await page.waitForFunction(()=>{const tabs=[...document.querySelectorAll('.settings-tabs > .el-tabs__header [role=tab]')];return tabs.length&&tabs.every(node=>node.getAttribute('aria-disabled')!=='true')&&!document.querySelector('.settings-tabs[inert]')})
}
/** Compare the actual label and first visible control, including multi-line help text. */
async function fields(page,selector,inline) {
 await page.locator(selector).waitFor({state:'visible'}).catch(async error=>{console.error('Form state',selector,await page.evaluate(()=>({width:innerWidth,selected:document.querySelector('.settings-tabs > .el-tabs__header [aria-selected=true]')?.textContent,personas:[...document.querySelectorAll('.personas-workspace .editor,.personas-workspace .persona-list')].map(node=>({class:node.className,display:getComputedStyle(node).display,rects:node.getClientRects().length})),text:document.body.innerText})));await page.screenshot({path:path.join(root,'.cache/settings-inline-failure.png')});throw error})
 const result=await page.locator(selector).evaluate(root=>[...root.querySelectorAll('.el-form-item')].filter(node=>node.getClientRects().length).map(row=>{
  const label=row.querySelector('.el-form-item__label'),control=row.querySelector('.el-form-item__content > .el-input, .el-form-item__content > .el-select, .el-form-item__content > .el-switch, .el-form-item__content > .el-input-number, .el-form-item__content > .model-field, .persona-name-row')
  if(!label||!control)return null
  const a=label.getBoundingClientRect(),b=control.getBoundingClientRect(),r=row.getBoundingClientRect()
  return {text:label.textContent.trim(),label:{x:a.x,right:a.right,top:a.top,bottom:a.bottom},control:{x:b.x,right:b.right,top:b.top,bottom:b.bottom},right:r.right}
 }).filter(Boolean))
 assert.ok(result.length,selector)
 for(const row of result) {
  if(inline) assert.ok(row.control.x>=row.label.right-1&&row.label.top<row.control.bottom&&row.control.top<row.label.bottom,JSON.stringify(row))
  else assert.ok(row.control.top>=row.label.bottom-1,JSON.stringify(row))
  assert.ok(row.control.right<=row.right+2,JSON.stringify(row))
 }
}
/** Confirm all visible controls share a horizontal band without introducing overflow. */
async function sameRow(locator) {
 const boxes=await locator.evaluateAll(nodes=>nodes.filter(node=>node.getClientRects().length).map(node=>{const b=node.getBoundingClientRect();return {x:b.x,y:b.y,right:b.right,height:b.height}}))
 assert.ok(boxes.length>=3)
 assert.ok(Math.max(...boxes.map(box=>box.y))-Math.min(...boxes.map(box=>box.y))<3,JSON.stringify(boxes))
 for(let i=1;i<boxes.length;i++)assert.ok(boxes[i].x>=boxes[i-1].right-1,JSON.stringify(boxes))
}
/** Cover form rows, protected persona styles, folded backup and matching cognition action rows. */
async function main() {
 try {
  application=await electron.launch({executablePath:require('electron'),args:['.',`--user-data-dir=${profile}`,'--test-hidden'],cwd:root,timeout:45000})
  const page=await application.firstWindow();await require('./test-account-login.cjs').ensureAccount(page)
  const errors=[];page.on('pageerror',error=>errors.push(error.message))
  await page.locator('.composer textarea').waitFor()
  await application.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows()[0].setSize(1440,1000))
  await page.getByRole('button',{name:'设置',exact:true}).click()
  await tab(page,'通用设置');await fields(page,'.nickname-inline',true);await fields(page,'.remote-access-form',true)
  const appearance=await page.locator('.appearance-row').evaluate(node=>{const a=node.querySelector('h2').getBoundingClientRect(),b=node.querySelector('.el-radio-group').getBoundingClientRect();return {right:a.right,x:b.x,top:a.top,bottom:a.bottom,y:b.y,end:b.bottom}})
  assert.ok(appearance.x>=appearance.right-1&&appearance.y<appearance.bottom&&appearance.top<appearance.end)
  await page.screenshot({path:path.join(root,'.cache/settings-inline-general-desktop.png')})
  await tab(page,'人格');await fields(page,'.persona-identity-form',true)
  const untouched=await page.locator('.personas-workspace .editor .el-form').last().getAttribute('class');assert.ok(untouched.includes('label-top'),'Reply style labels keep their original layout')
  await tab(page,'模型设置');await fields(page,'.connection-fields',true)
  await tab(page,'联网搜索');await fields(page,'.web-fields',true)
  await page.screenshot({path:path.join(root,'.cache/settings-inline-web-desktop.png')})
  await tab(page,'长期记忆')
  const memory=page.locator('.cognition-workspace:visible')
  await sameRow(memory.locator('.switches > .el-switch'))
  await sameRow(memory.locator('.import-actions > button'))
  assert.deepEqual(await memory.locator('.import-actions > button').allTextContents(),['刷新','下载记忆模板','快速导入记忆'])
  assert.equal(await memory.locator('.memory-backup-details').getAttribute('open'),null)
  await memory.locator('.memory-backup-details > summary').click()
  await memory.getByRole('button',{name:'保存预算',exact:true}).waitFor()
  await memory.locator('.memory-backup-details > summary').click()
  await sameRow(memory.locator('.memory-search .el-select, .memory-search .el-input, .memory-search button'))
  const offset=await memory.evaluate(node=>node.querySelector('.import-actions').getBoundingClientRect().top-node.querySelector('.switches').getBoundingClientRect().bottom)
  await page.screenshot({path:path.join(root,'.cache/settings-inline-memory-desktop.png')})
  await tab(page,'知识图谱')
  const graph=page.locator('.cognition-workspace:visible')
  await sameRow(graph.locator('.switches > .el-switch'))
  await sameRow(graph.locator('.import-actions button'))
  assert.deepEqual(await graph.locator('.import-actions button').allTextContents(),['刷新','下载导入模板','导入实体和关系','检索归属维护'])
  const graphOffset=await graph.evaluate(node=>node.querySelector('.import-actions').getBoundingClientRect().top-node.querySelector('.switches').getBoundingClientRect().bottom)
  assert.ok(Math.abs(offset-graphOffset)<2)
  await graph.getByRole('button',{name:'检索归属维护',exact:true}).click()
  const scope=await graph.locator('.recall-scope-manager > section').evaluate(node=>{const b=node.getBoundingClientRect(),p=node.closest('.import-actions').getBoundingClientRect();return {x:b.x,right:b.right,start:p.x,end:p.right}})
  assert.ok(scope.x>=scope.start-1&&scope.right<=scope.end+1,JSON.stringify(scope))
  await graph.getByRole('button',{name:'收起检索归属维护',exact:true}).click()
  await page.screenshot({path:path.join(root,'.cache/settings-inline-graph-desktop.png')})
  await application.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows()[0].setMinimumSize(300,480))
  for(const width of [390,320]) {
   await application.evaluate(({BrowserWindow},width)=>BrowserWindow.getAllWindows()[0].setSize(width,900),width)
   await page.waitForFunction(width=>innerWidth===width,width)
   await page.reload();await page.locator('.settings-tabs').waitFor()
   await tab(page,'通用设置');await fields(page,'.nickname-inline',false)
   await tab(page,'人格');await page.locator('.persona-list .profile').first().click();await fields(page,'.persona-identity-form',false)
   const name=await page.locator('.persona-name-row').evaluate(node=>{const p=node.getBoundingClientRect();return [...node.children].every(child=>child.getBoundingClientRect().right<=p.right+1)})
   assert.ok(name)
   await tab(page,'模型设置');await fields(page,'.connection-fields',false)
   await page.screenshot({path:path.join(root,`.cache/settings-inline-model-phone-${width}.png`)})
   await tab(page,'联网搜索');await fields(page,'.web-fields',false)
   assert.equal(await page.locator('.settings-tabs > .el-tabs__content').evaluate(node=>node.scrollWidth<=node.clientWidth+1),true,'Phone settings must not overflow horizontally')
   await page.screenshot({path:path.join(root,`.cache/settings-inline-web-phone-${width}.png`)})
  }
  assert.deepEqual(errors,[])
  console.log('Settings inline passed: desktop labels/controls, untouched persona style, aligned cognition switches/actions/filters, folded backup, scope expansion and 390/320px phone layouts.')
 }finally{if(application)await application.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
