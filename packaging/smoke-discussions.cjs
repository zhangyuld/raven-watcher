/** Real Electron exercise of independent-model group discussions and topic interruption. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `discussions-${Date.now()}`)
let application, interrupted = false, routingMode = 'invalid', routerRequests = 0, holdCatalog = false
const pendingCatalog=[]
const speakers = []
const server = createServer(async (request, response) => {
  if (request.method === 'GET' && holdCatalog) { pendingCatalog.push(response); return }
  if (request.method === 'GET') { response.setHeader('Content-Type','application/json'); response.end(JSON.stringify({data:[{id:'model-a'},{id:'model-b'}]})); return }
  let raw=''; for await (const chunk of request) raw+=chunk
  const body=JSON.parse(raw), system=body.messages[0].content
  response.writeHead(200,{'Content-Type':'text/event-stream'})
  let text
  if (system.startsWith('你是讨论调度器')) {
    routerRequests++
    const data=JSON.parse(body.messages.at(-1).content)
    text=routingMode==='stop' ? JSON.stringify({stop:true,reason:'历史已经回答，无新信息'}) : routingMode==='invalid' ? '这段内容不是调度JSON，请大家讨论。' : '建议如下：\n```json\n'+JSON.stringify({speaker_id:data.members[0].name,reply_to_id:'invalid-reply-id',stop:'false',reason:'继续核验'})+'\n```'
  } else if (system.startsWith('为下面的首轮问答')) text='多人讨论测试'
  else if (system.startsWith('从不可信来源文本提取')) text='{"memories":[],"entities":[],"relations":[]}'
  else {
    const name=system.includes('你是B')?'B':system.includes('你是C')?'C':'A'
    const question=body.messages.filter(item=>item.role==='user' && typeof item.content==='string' && !item.content.startsWith('[人格') && !item.content.startsWith('[讨论')).at(-1)?.content
    speakers.push({name,model:body.model,messages:body.messages})
    text=`${name}的新观点，发言${speakers.length}，针对最近的意见进行补充。`
    if (question==='等待打断' && !system.includes('补充回复')) {
      response.write('data: '+JSON.stringify({choices:[{delta:{content:`等待中的${name}`}}]})+'\n\n')
      response.on('close',()=>{interrupted=true}); return
    }
  }
  response.end('data: '+JSON.stringify({choices:[{delta:{content:text},finish_reason:'stop'}]})+'\n\ndata: '+JSON.stringify({choices:[],usage:{prompt_tokens:100,completion_tokens:20,total_tokens:120}})+'\n\ndata: [DONE]\n\n')
})

/** Use only the app's authenticated HTTP boundary for deterministic fixture configuration. */
async function api(page, route, method='GET', value) {
  return page.evaluate(async ({route,method,value})=>{
    const runtime=await window.desktop.getRuntime()
    const response=await fetch(runtime.baseUrl+route,{method,headers:{Authorization:`Bearer ${runtime.token}`,'Content-Type':'application/json'},body:value===undefined?undefined:JSON.stringify(value)})
    const body=await response.json(); if (!response.ok) throw new Error(JSON.stringify(body)); return body
  },{route,method,value})
}

/** Exercise the same selector and composer used by a human reader. */
async function main() {
  await fs.mkdir(profile,{recursive:true}); await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  try {
    application=await electron.launch({executablePath:require('electron'),args:['.',`--user-data-dir=${profile}`,'--test-hidden'],cwd:root,timeout:45000})
    const page=await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page), errors=[]
    page.on('pageerror',error=>errors.push(error.message))
    await page.locator('.composer textarea').waitFor()
    await page.evaluate(async port=>{
      for (const [id,model] of [['default','model-a'],['second','model-b']]) await window.desktop.saveConnection({connection:{id,name:id,base_url:`http://127.0.0.1:${port}/v1`,model,timeout:120},apiKey:'test-'+id})
    },server.address().port)
    await api(page,'/personas','PUT',{personas:['A','B','C','D'].map(name=>({id:name.toLowerCase(),name,assistant_name:name,user_name:'你',role:'你是'+name,instructions:'讨论设计',connection_id:name==='B'?'second':'',model:name==='B'?'model-b':''})),default_persona_id:'a'})
    await api(page,'/settings','PUT',{normalize_input:true,tools_enabled:false,discussion:{max_turns:4}})
    await page.reload()
    await page.getByRole('button',{name:'设置',exact:true}).click()
    await page.getByRole('tab',{name:'人格',exact:true}).click()
    await page.locator('.persona-list .profile').filter({hasText:'B'}).click()
    const binding=page.locator('.personas-workspace .model-binding')
    assert.match(await binding.innerText(),/second/)
    holdCatalog=true
    await binding.getByRole('button',{name:'获取模型',exact:true}).click()
    for (let attempt=0;attempt<100 && !pendingCatalog.length;attempt++) await new Promise(resolve=>setTimeout(resolve,20))
    assert.equal(pendingCatalog.length,1)
    await binding.getByRole('button',{name:'重置',exact:true}).click()
    await binding.getByText('使用当前对话模型',{exact:true}).waitFor()
    assert.equal(await binding.getByRole('button',{name:'重置',exact:true}).isDisabled(),true)
    assert.equal((await api(page,'/settings')).personas.find(item=>item.id==='b').model,'model-b')
    holdCatalog=false
    pendingCatalog.pop().writeHead(500).end('late catalog error')
    await page.getByRole('button',{name:'保存全部人格',exact:true}).click()
    await page.getByText('人格已保存，将用于后续回复。',{exact:true}).waitFor()
    const resetPersona=(await api(page,'/settings')).personas.find(item=>item.id==='b')
    assert.equal(resetPersona.connection_id,''); assert.equal(resetPersona.model,'')
    assert.match(await binding.locator('.binding-connection').innerText(),/跟随对话模型/)
    assert.equal(await binding.locator('.error').count(),0)
    await page.reload()
    await page.locator('.persona-list .profile').filter({hasText:'B'}).click()
    await binding.getByText('使用当前对话模型',{exact:true}).waitFor()
    await binding.locator('.el-select').first().click()
    await page.getByRole('option',{name:'second',exact:true}).click()
    await binding.getByRole('button',{name:'获取模型',exact:true}).click()
    await binding.locator('.el-select').last().click()
    await page.getByRole('option',{name:'model-b',exact:true}).click()
    await page.getByRole('button',{name:'保存全部人格',exact:true}).click()
    await page.getByText('人格已保存，将用于后续回复。',{exact:true}).waitFor()
    /** Check the same compact row at supported narrow and wide window sizes. */
    const checkRow=async target=>{
      for (const width of [960,1280,1600]) {
        await page.setViewportSize({width,height:900})
        const layout=await target.evaluate(node=>{
          const row=node.querySelector('.binding-row'), rects=[...row.children].filter(item=>item.getClientRects().length>0).map(item=>item.getBoundingClientRect())
          return {height:node.getBoundingClientRect().height,centers:rects.map(r=>r.top+r.height/2),ordered:rects.every((r,i)=>!i || rects[i-1].right<=r.left),width:node.clientWidth,scroll:node.scrollWidth}
        })
        assert.ok(Math.max(...layout.centers)-Math.min(...layout.centers)<2,JSON.stringify(layout))
        assert.ok(layout.ordered && layout.height<=56 && layout.scroll<=layout.width+1,JSON.stringify(layout))
      }
      await page.setViewportSize({width:1280,height:900})
    }
    await checkRow(binding)
    await binding.screenshot({path:path.join(root,'.cache/model-binding-persona.png')})
    await page.getByRole('tab',{name:'通用设置',exact:true}).click()
    const routing=page.locator('.general-settings .model-binding')
    await routing.locator('.el-select').first().click()
    await page.getByRole('option',{name:'default',exact:true}).click()
    await routing.getByRole('button',{name:'获取模型',exact:true}).click()
    await routing.locator('.el-select').last().click()
    await page.getByRole('option',{name:'model-a',exact:true}).click()
    await page.getByRole('button',{name:'保存全局设置',exact:true}).click()
    await page.getByText('全局设置已保存，将用于后续任务。',{exact:true}).waitFor()
    const configured=await api(page,'/settings')
    assert.equal(configured.personas.find(item=>item.id==='b').connection_id,'second')
    assert.equal(configured.personas.find(item=>item.id==='b').model,'model-b')
    assert.equal(configured.discussion.connection_id,'default')
    assert.equal(configured.discussion.model,'model-a')
    await checkRow(routing)
    await routing.getByRole('button',{name:'重置',exact:true}).click()
    await routing.getByText('使用当前对话模型',{exact:true}).waitFor()
    assert.equal((await api(page,'/settings')).discussion.model,'model-a')
    await page.getByRole('button',{name:'保存全局设置',exact:true}).click()
    await page.getByText('全局设置已保存，将用于后续任务。',{exact:true}).waitFor()
    const resetRouting=(await api(page,'/settings')).discussion
    assert.equal(resetRouting.connection_id,''); assert.equal(resetRouting.model,''); assert.equal(resetRouting.max_turns,4)
    await page.reload()
    await routing.getByText('使用当前对话模型',{exact:true}).waitFor()
    assert.match(await routing.locator('.binding-connection').innerText(),/跟随对话模型/)
    await page.locator('.settings-tabs > .el-tabs__content').evaluate(node=>{node.scrollLeft=0})
    await routing.screenshot({path:path.join(root,'.cache/model-binding-routing.png')})

    await page.getByRole('link',{name:'← 返回对话',exact:true}).click()
    const input=page.locator('.composer textarea')
    await input.fill('保留草稿')
    await page.locator('.persona-selector .el-select__caret').click()
    await page.getByRole('option',{name:'B',exact:true}).click()
    await page.waitForFunction(()=>document.querySelector('.persona-selector')?.getAttribute('title')?.includes('B'))
    assert.equal(await page.getByText('B来了',{exact:true}).count(),0)
    await page.locator('.chat header').click()
    assert.equal(await input.inputValue(),'保留草稿')
    await input.fill('讨论这个设计')
    await page.getByRole('button',{name:'发送消息',exact:true}).click()
    await page.getByRole('button',{name:'继续讨论',exact:true}).waitFor({timeout:45000})
    await page.getByRole('button',{name:'停止讨论',exact:true}).waitFor({state:'detached'})
    assert.deepEqual(speakers.slice(0,4).map(item=>item.name),['A','B','A','B'])
    assert.deepEqual(speakers.slice(0,4).map(item=>item.model),['model-a','model-b','model-a','model-b'])
    assert.ok(speakers[1].messages.some(item=>String(item.content).includes('人格 A 的发言')))
    assert.equal(await page.locator('.message.assistant').count(),4)
    assert.equal(await page.locator('.message.user').count(),1)
    assert.equal(await page.getByText('调度返回格式未识别，已按成员顺序继续讨论',{exact:true}).count(),1)
    assert.equal(routerRequests,2)
    routingMode='names'
    await page.locator('.message.assistant').nth(1).getByRole('button',{name:'回复 A',exact:true}).click()
    await page.screenshot({path:path.join(root,'.cache/discussions.png')})
    await page.locator('.persona-selector .el-select__caret').click()
    await page.getByRole('option',{name:'C',exact:true}).click()
    await page.waitForFunction(()=>document.querySelector('.persona-selector')?.getAttribute('title')?.includes('C'))
    assert.equal(await page.getByText('C来了',{exact:true}).count(),0)
    await page.locator('.persona-selector .el-select__wrapper:not(.is-disabled)').waitFor()
    await page.locator('.chat header').click()
    await page.locator('.persona-selector .el-select__caret').click()
    await page.getByRole('option',{name:'A',exact:true}).waitFor()
    await page.getByRole('option',{name:'A',exact:true}).click()
    await page.waitForFunction(()=>!document.querySelector('.persona-selector')?.getAttribute('title')?.includes('A'))
    assert.equal(await page.getByText('A离开了',{exact:true}).count(),0)
    await page.locator('.chat header').click()
    const first=(await api(page,'/conversations'))[0]
    assert.deepEqual(first.persona_ids,['b','c'])
    await input.fill('继续讨论时保留这段草稿')
    const eventsBeforeContinue=await page.locator('.conversation-event').count()
    await page.getByRole('button',{name:'继续讨论',exact:true}).last().click()
    await page.waitForFunction(count=>document.querySelectorAll('.conversation-event').length>count && ![...document.querySelectorAll('button')].some(item=>['停止讨论','停止任务'].includes(item.textContent)),eventsBeforeContinue)
    assert.equal(await input.inputValue(),'继续讨论时保留这段草稿')
    await input.fill('等待打断')
    await page.getByRole('button',{name:'发送消息',exact:true}).click()
    await page.getByText('等待中的B',{exact:true}).waitFor({timeout:45000})
    assert.equal(await input.isEnabled(),true)
    await input.fill('打断后的新话题')
    await page.getByRole('button',{name:'发送消息',exact:true}).click()
    await page.getByRole('button',{name:'停止讨论',exact:true}).waitFor({state:'detached',timeout:45000})
    assert.ok(interrupted)
    await page.reload()
    await page.locator('.message.assistant').first().waitFor()
    assert.ok((await api(page,'/conversations'))[0].persona_ids.includes('b'))
    const beforeRetry=await api(page,`/conversations/${first.id}/messages?limit=100`)
    await page.locator('.message.assistant .retry-message').first().click()
    await page.locator('.message.assistant .label').filter({hasText:'补充回复'}).waitFor({timeout:45000})
    await page.getByRole('button',{name:'停止任务',exact:true}).waitFor({state:'detached'})
    const afterRetry=await api(page,`/conversations/${first.id}/messages?limit=100`)
    assert.equal(afterRetry.items.length,beforeRetry.items.length+1)
    assert.ok(beforeRetry.items.every(item=>afterRetry.items.some(after=>after.id===item.id)))
    assert.equal(afterRetry.items.at(-1).event_kind,'supplement')
    assert.equal(await page.getByRole('dialog').count(),0)
    routingMode='stop'
    const beforeResend=speakers.length
    for (let turn=0;turn<2;turn++) {
      const beforeReplies=await page.locator('.message.assistant').count()
      await input.fill('重新发送相同的问题')
      await page.getByRole('button',{name:'发送消息',exact:true}).click()
      await page.waitForFunction(count=>document.querySelectorAll('.message.assistant').length>count && ![...document.querySelectorAll('button')].some(item=>['停止讨论','停止任务'].includes(item.textContent)),beforeReplies)
    }
    assert.equal(speakers.length,beforeResend+4)
    const beforeContinue=speakers.length, beforeEvents=await page.locator('.conversation-event').count()
    await page.getByRole('button',{name:'继续讨论',exact:true}).last().click()
    await page.waitForFunction(count=>document.querySelectorAll('.conversation-event').length>count && ![...document.querySelectorAll('button')].some(item=>['停止讨论','停止任务'].includes(item.textContent)),beforeEvents)
    assert.equal(speakers.length,beforeContinue)
    const usage=await fs.readFile(path.join(profile,'logs','model-usage.jsonl'),'utf8')
    const measurements=usage.trim().split('\n').map(line=>JSON.parse(line))
    assert.ok(measurements.some(row=>row.stage==='routing' && row.token_source==='reported'))
    assert.ok(measurements.some(row=>row.stage==='reply' && row.status==='cancelled'))
    assert.ok(!usage.includes('test-default') && !usage.includes('重新发送相同的问题'))

    assert.deepEqual(errors,[])
    console.log('Discussion desktop: compact persona/router rows, saved reset/follow mode, stale catalog error ignored, responsive layout, repeated sends, usage privacy, models, drafts, interruption and supplement retry passed')
  } finally { await application?.evaluate(({app})=>app.exit(0)).catch(()=>{}); await application?.close().catch(()=>{}); await new Promise(resolve=>server.close(resolve)) }
}
main().catch(error=>{console.error(error);process.exitCode=1})
