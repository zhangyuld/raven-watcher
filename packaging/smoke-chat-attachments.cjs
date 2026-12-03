/** Verify chat attachments through Electron, native clipboard bridge, real parsing and multimodal SSE. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const path = require('node:path')
const fs = require('node:fs/promises')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `chat-attachments-${Date.now()}`)
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aRZkAAAAASUVORK5CYII=', 'base64')
let application, expectedDocument, rejectImage = false
const observed = []
const server = createServer(async (request, response) => {
  if (request.method === 'GET') { response.setHeader('Content-Type','application/json'); response.end(JSON.stringify({data:[{id:'vision-test'}]})); return }
  let raw = ''
  for await (const chunk of request) raw += chunk
  const body = JSON.parse(raw)
  const auxiliary = body.messages[0]?.content?.startsWith('为下面的首轮问答') || body.messages[0]?.content?.startsWith('从不可信来源文本提取')
  if (!auxiliary && rejectImage) { rejectImage = false; response.writeHead(400); response.end('{}'); return }
  response.writeHead(200,{'Content-Type':'text/event-stream'})
  let delta, finish = 'stop'
  if (auxiliary) delta = {content:body.messages[0].content.startsWith('为下面') ? '附件审查' : '{"memories":[],"entities":[],"relations":[]}'}
  else {
    observed.push(body)
    if (!body.messages.some(item=>item.role==='tool')) {
      delta = {tool_calls:[{index:0,id:'attachment-call',type:'function',function:{name:'attachment_read',arguments:JSON.stringify({attachment_id:expectedDocument,query:'TAIL-MARKER'})}}]}
      finish = 'tool_calls'
    } else delta = {content:'附件核验完成：TAIL-MARKER'}
  }
  response.end('data: '+JSON.stringify({choices:[{delta,finish_reason:finish}]})+'\n\ndata: [DONE]\n\n')
})

/** Wait for durable file IDs, without accessing application state through Vue internals. */
async function drafts(page) {
  return page.evaluate(async () => {
    const runtime = await window.desktop.getRuntime()
    return (await fetch(runtime.baseUrl+'/chat-drafts',{headers:{Authorization:`Bearer ${runtime.token}`}})).json()
  })
}

/** Exercise user input, route restoration, accepted file-only turns and inline retry. */
async function main() {
  await fs.mkdir(profile,{recursive:true})
  const files = Array.from({length:8},(_,index)=>path.join(profile,`文档-${index}.md`))
  await Promise.all(files.map((file,index)=>fs.writeFile(file,`# 文档 ${index}\n这是附件正文。`)))
  const native = path.join(profile,'native.md')
  await fs.writeFile(native,'# 长文档\n'+('正文'.repeat(8000))+'\nTAIL-MARKER')
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  try {
    application = await electron.launch({executablePath:require('electron'),args:['.',`--user-data-dir=${profile}`,'--test-hidden'],cwd:root,timeout:45000})
    const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
    const errors=[]
    page.on('pageerror',error=>errors.push(error.message))
    await page.locator('.composer textarea').waitFor()
    await page.evaluate(async port=>window.desktop.saveConnection({connection:{id:'default',name:'附件测试',base_url:`http://127.0.0.1:${port}/v1`,model:'vision-test',timeout:120},apiKey:'test-key'}),server.address().port)
    await page.reload()
    const input=page.locator('.composer textarea')
    await input.fill('保留原来的输入')
    const originalHeight=await page.locator('.composer').evaluate(node=>node.clientHeight)
    const retryFile=path.join(profile,'retry.md')
    await fs.writeFile(retryFile,'重试上传后正文保持完整')
    let rejectUpload=true
    await page.route('**/chat-attachments',route=>{
      if (route.request().method()==='POST' && rejectUpload) { rejectUpload=false; return route.abort('failed') }
      return route.continue()
    })
    await page.locator('.file-input').setInputFiles(retryFile)
    const retryCard=page.locator('.composer .attachment-card').filter({hasText:'retry.md'})
    await retryCard.getByRole('button',{name:'重试附件 retry.md',exact:true}).click()
    await page.waitForFunction(()=>document.querySelectorAll('.composer .attachment-card').length===1 && !document.querySelector('.composer .attachment-status'))
    await retryCard.hover()
    await retryCard.locator('.attachment-remove').click()
    await page.waitForFunction(()=>!document.querySelector('.composer .attachment-card'))
    await page.unroute('**/chat-attachments')
    await page.locator('.capability-trigger').click()
    const chooserEvent=page.waitForEvent('filechooser')
    await page.getByRole('button',{name:'＋ 添加文件',exact:true}).click()
    await (await chooserEvent).setFiles(files)
    await page.waitForFunction(()=>document.querySelectorAll('.composer .attachment-card').length===8 && !document.querySelector('.composer .attachment-status'))
    assert.equal(await input.inputValue(),'保留原来的输入')
    await application.evaluate(({clipboard}, file) => {
      globalThis.originalClipboardMethods={formats:clipboard.availableFormats,read:clipboard.readBuffer}
      clipboard.availableFormats=()=>['FileNameW']
      clipboard.readBuffer=()=>Buffer.from(file+'\0\0','utf16le')
    },native)
    await input.evaluate(node=>node.dispatchEvent(new ClipboardEvent('paste',{clipboardData:new DataTransfer(),bubbles:true,cancelable:true})))
    await page.waitForFunction(()=>document.querySelectorAll('.composer .attachment-card').length===9 && !document.querySelector('.composer .attachment-notice.muted'))
    await application.evaluate(({clipboard})=>{clipboard.availableFormats=globalThis.originalClipboardMethods.formats;clipboard.readBuffer=globalThis.originalClipboardMethods.read})
    /** Paste a real File entry without mutating the operating system clipboard. */
    const pasteImage=async()=>input.evaluate((node,bytes)=>{
      const data=new DataTransfer()
      data.items.add(new File([new Uint8Array(bytes)],'粘贴图片.png',{type:'image/png'}))
      const event=new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true})
      node.dispatchEvent(event)
      return event.defaultPrevented
    },Array.from(png))
    assert.equal(await pasteImage(),true)
    await page.waitForFunction(()=>document.querySelectorAll('.composer .attachment-card').length===10 && !document.querySelector('.composer .attachment-status'))
    assert.equal(await input.inputValue(),'保留原来的输入')
    await page.locator('.file-input').setInputFiles(retryFile)
    await page.getByText('每条消息最多10个附件',{exact:true}).waitFor()
    assert.equal(await page.locator('.composer .attachment-card').count(),10)
    const geometry=await page.locator('.composer').evaluate(node=>{
      const strip=node.querySelector('.attachment-strip'), text=node.querySelector('textarea'), cards=[...strip.children]
      return {height:node.clientHeight,wrap:getComputedStyle(strip).flexWrap,overflow:getComputedStyle(strip).overflowX,width:strip.clientWidth,scroll:strip.scrollWidth,top:cards.map(item=>item.offsetTop),inputTop:text.getBoundingClientRect().top,stripBottom:strip.getBoundingClientRect().bottom}
    })
    assert.equal(geometry.wrap,'nowrap')
    assert.equal(geometry.overflow,'auto')
    assert.ok(geometry.scroll>geometry.width)
    assert.equal(new Set(geometry.top).size,1)
    assert.ok(geometry.height>originalHeight+70)
    assert.ok(geometry.inputTop>=geometry.stripBottom)
    const first=page.locator('.composer .attachment-card').first()
    assert.equal(await first.locator('.attachment-remove').evaluate(node=>getComputedStyle(node).opacity),'0')
    await first.hover()
    await page.waitForFunction(()=>getComputedStyle(document.querySelector('.composer .attachment-remove')).opacity==='1')
    await first.locator('.attachment-remove').click()
    await page.waitForFunction(()=>document.querySelectorAll('.composer .attachment-card').length===9)
    await input.fill('$')
    await page.locator('.capability-picker').waitFor()
    assert.equal(await page.getByRole('button',{name:'＋ 添加文件',exact:true}).count(),0)
    await input.fill('保留原来的输入')
    await page.getByRole('button',{name:'设置',exact:true}).click()
    await page.getByRole('link',{name:'← 返回对话',exact:true}).click()
    assert.equal(await input.inputValue(),'保留原来的输入')
    await page.reload()
    await page.waitForFunction(()=>document.querySelectorAll('.composer .attachment-card').length===9 && !document.querySelector('.composer .attachment-status'))
    const saved=await drafts(page)
    const metadata=await page.evaluate(async ids=>{
      const runtime=await window.desktop.getRuntime()
      return Promise.all(ids.map(async id=>(await fetch(runtime.baseUrl+'/chat-attachments/'+id,{headers:{Authorization:`Bearer ${runtime.token}`}})).json()))
    },saved[''].attachment_ids)
    expectedDocument=metadata.find(item=>item.name==='native.md').id
    await page.getByRole('button',{name:'收起对话侧栏',exact:true}).click()
    await page.getByRole('button',{name:'展开对话侧栏',exact:true}).waitFor()
    await page.reload()
    await page.getByRole('button',{name:'展开对话侧栏',exact:true}).waitFor()
    const attachment=page.locator('.composer').getByRole('button',{name:'预览附件 native.md',exact:true})
    await attachment.click()
    const pane=page.getByRole('complementary',{name:'聊天侧栏',exact:true})
    await pane.getByRole('heading',{name:'长文档',exact:true}).waitFor()
    const previewTools=pane.locator('.preview-tools')
    await previewTools.getByText('Markdown 预览',{exact:true}).waitFor()
    await previewTools.getByRole('button',{name:'下载',exact:true}).waitFor()
    await previewTools.getByRole('button',{name:'本机应用打开',exact:true}).waitFor()
    const reader=pane.locator('.preview-reading')
    await reader.evaluate(node=>{node.scrollTop=100})
    const header=page.locator('.chat-header')
    const expand=header.getByRole('button',{name:'展开侧栏',exact:true})
    assert.equal(await expand.count(),0)
    assert.equal((await pane.boundingBox()).y,(await header.boundingBox()).y)
    await header.getByRole('button',{name:'收起侧栏',exact:true}).click()
    assert.equal(await page.locator('.attachment-pane').evaluate(node=>node.getBoundingClientRect().width),0)
    const position=await expand.boundingBox()
    const refresh=await header.getByRole('button',{name:'刷新当前对话',exact:true}).boundingBox()
    assert.ok(position.x+position.width<=refresh.x)
    await page.getByRole('button',{name:'展开对话侧栏',exact:true}).click()
    await expand.click()
    assert.equal(await expand.count(),0)
    assert.equal(await reader.evaluate(node=>node.scrollTop),100)
    await pane.getByRole('button',{name:'关闭 native.md',exact:true}).click()
    assert.equal(await input.inputValue(),'保留原来的输入')
    await page.screenshot({path:path.join(root,'.cache/chat-attachments.png')})
    await input.fill('')
    assert.equal(await page.getByRole('button',{name:'发送消息',exact:true}).isEnabled(),true)
    await page.getByRole('button',{name:'发送消息',exact:true}).click()
    await page.getByText('附件核验完成：TAIL-MARKER',{exact:true}).waitFor({timeout:45000})
    assert.equal(await page.locator('.composer .attachment-card').count(),0)
    assert.equal(await page.locator('.message.user .attachment-card').count(),9)
    assert.ok(observed[0].messages.some(item=>Array.isArray(item.content)&&item.content.some(block=>block.type==='image_url')))
    assert.ok(observed[0].tools.some(item=>item.function.name==='attachment_read'))
    assert.ok(!observed[0].tools.some(item=>item.function.name==='web_search'))
    const historyImage=page.locator('.message.user').getByRole('button',{name:'预览图片 粘贴图片.png',exact:true})
    await historyImage.click()
    const dialog=page.getByRole('dialog',{name:'粘贴图片.png',exact:true})
    await dialog.waitFor()
    await page.waitForFunction(()=>document.querySelector('.attachment-preview')?.naturalWidth===1)
    const fit=dialog.getByRole('button',{name:'适应窗口',exact:true})
    await fit.hover()
    assert.equal(await fit.evaluate(button=>getComputedStyle(button,'::after').visibility),'hidden')
    await page.waitForFunction(()=>getComputedStyle(document.querySelector('.image-toolbar [aria-label="适应窗口"]'),'::after').visibility==='visible')
    const viewport=await page.evaluate(()=>({width:innerWidth,height:innerHeight}))
    await page.setViewportSize({width:320,height:400})
    const controls=await dialog.locator('.image-toolbar button').evaluateAll(buttons=>buttons.map(button=>{
      const {top,right,bottom,left}=button.getBoundingClientRect()
      return {top,right,bottom,left}
    }))
    assert.equal(controls.length,5)
    assert.ok(controls.every(control=>control.top===controls[0].top && control.left>=0 && control.right<=320 && control.bottom<=400))
    await page.setViewportSize(viewport)
    await dialog.getByRole('button',{name:'放大图片',exact:true}).click()
    assert.match(await dialog.locator('.attachment-preview').getAttribute('style'), /scale\(1\.25\)/)
    await dialog.getByRole('button',{name:'Close this dialog'}).click()
    rejectImage=true
    await pasteImage()
    await page.waitForFunction(()=>document.querySelectorAll('.composer .attachment-card').length===1 && !document.querySelector('.composer .attachment-status'))
    await page.getByRole('button',{name:'发送消息',exact:true}).click()
    await page.locator('.message.assistant .retry-message').waitFor({timeout:45000})
    await page.locator('.message.assistant .retry-message').click()
    await page.waitForFunction(()=>document.querySelectorAll('.message.assistant .retry-message').length===0 && document.querySelectorAll('.message.assistant .content').length===2)
    await page.reload()
    await page.locator('.message.user .attachment-card').first().waitFor()
    assert.deepEqual(errors,[])
    console.log('Chat attachments: file chooser, image/native paste, horizontal cards, draft restore, multimodal document reading, file-only send and retry passed')
  } finally {
    await application?.evaluate(({app})=>app.exit(0)).catch(()=>{})
    await application?.close().catch(()=>{})
    await new Promise(resolve=>server.close(resolve))
  }
}
main().catch(error=>{console.error(error);process.exitCode=1})
