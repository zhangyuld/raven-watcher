/** Verify curated activation, LangGraph execution and generated PNG preview in Electron. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `bundled-tools-${Date.now()}`)
let application
const server = createServer(async (request, response) => {
  if (request.method === 'GET') { response.setHeader('Content-Type','application/json'); response.end(JSON.stringify({data:[{id:'tool-test'}]})); return }
  let raw = ''
  for await (const chunk of request) raw += chunk
  const body = JSON.parse(raw)
  response.writeHead(200, {'Content-Type':'text/event-stream'})
  let delta, finish = 'stop'
  if (body.messages[0]?.content?.startsWith('为下面的首轮问答')) delta = {content:'图表测试'}
  else if (body.messages[0]?.content?.startsWith('从不可信来源文本提取')) delta = {content:'{"memories":[],"entities":[],"relations":[]}'}
  else if (body.messages.at(body.messages.findLastIndex(item => item.role === 'user'))?.content === '最终文件验证') {
    const lastUser = body.messages.findLastIndex(item => item.role === 'user')
    const count = body.messages.slice(lastUser + 1).filter(item => item.role === 'tool').length
    if (count < 2) {
      delta = {tool_calls:[{index:0,id:`write-${count}`,type:'function',function:{name:'write_text',arguments:JSON.stringify({path:'报告/最终.md',text:count ? '# 最终文件\n\n**最终内容**\n<script>window.previewUnsafe=true</script>' : '# 中间版本'})}}]}
      finish = 'tool_calls'
    } else delta = {content:'最终文件已生成。'}
    await new Promise(resolve=>setTimeout(resolve,600))
  }
  else if (body.messages.some(item => item.role === 'tool')) delta = {content:'图表已生成，可以预览或下载。'}
  else {
    assert.ok(body.tools.some(item => item.function.name === 'draw_chart'))
    assert.ok(!body.tools.some(item => item.function.name === 'run_python'))
    delta = {tool_calls:[{index:0,id:'chart-call',type:'function',function:{name:'draw_chart',arguments:JSON.stringify({type:'bar',labels:['甲','乙'],series:[{name:'计数',values:[1,2]}],title:'渡鸦测试'})}}]}
    finish = 'tool_calls'
  }
  response.end('data: '+JSON.stringify({choices:[{delta,finish_reason:finish}]})+'\n\ndata: [DONE]\n\n')
})

/** Drive the real desktop against a deterministic local model endpoint. */
async function main() {
  await fs.mkdir(profile,{recursive:true})
  await new Promise(resolve => server.listen(0,'127.0.0.1',resolve))
  try {
    application = await electron.launch({executablePath:require('electron'),args:['.',`--user-data-dir=${profile}`,'--test-hidden'],cwd:root,timeout:45000})
    await application.evaluate(({session}, destination) => {
      globalThis.ravenToolDownload = null
      session.defaultSession.on('will-download', (_event, item) => {
        globalThis.ravenToolDownload = {name:item.getFilename(),state:'pending'}
        item.setSavePath(destination)
        item.once('done', (_event, state) => { globalThis.ravenToolDownload.state = state })
      })
    }, path.join(profile,'chart.png'))
    const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
    const errors=[]
    page.on('pageerror', error=>errors.push(error.message))
    await page.locator('.composer textarea').waitFor()
    await page.evaluate(async port=>window.desktop.saveConnection({connection:{id:'default',name:'工具验证',base_url:`http://127.0.0.1:${port}/v1`,model:'tool-test',timeout:120},apiKey:'test-only'}),server.address().port)
    await page.evaluate(async () => {
      const runtime = await window.desktop.getRuntime()
      const headers = {Authorization:`Bearer ${runtime.token}`,'Content-Type':'application/json'}
      const response = await fetch(runtime.baseUrl+'/settings',{headers})
      const settings = await response.json()
      const saved = await fetch(runtime.baseUrl+'/settings',{method:'PUT',headers,body:JSON.stringify({normalize_input:settings.normalize_input,tools_enabled:true,welcome_message:settings.welcome_message})})
      if (!saved.ok) throw new Error('Test settings failed')
    })
    await page.reload()
    await page.getByRole('button',{name:'设置',exact:true}).click()
    await page.getByRole('tab',{name:'工具',exact:true}).click()
    const chart = page.locator('.tool').filter({has:page.locator('strong[title="draw_chart"]')})
    await chart.getByRole('button',{name:'停用',exact:true}).click()
    await chart.getByRole('button',{name:'启用',exact:true}).waitFor()
    await chart.getByRole('button',{name:'启用',exact:true}).click()
    await chart.getByRole('button',{name:'停用',exact:true}).waitFor()
    const python = page.locator('.tool').filter({has:page.locator('strong[title="run_python"]')})
    await python.getByRole('button',{name:'确认后启用',exact:true}).waitFor()
    await page.getByRole('link',{name:'← 返回对话',exact:true}).click()
    await page.locator('.composer textarea').fill('生成一个柱状图')
    await page.getByRole('button',{name:'发送消息',exact:true}).click()
    await page.getByText('图表已生成，可以预览或下载。',{exact:true}).waitFor({timeout:45000})
    const files=page.locator('.message.assistant .message-artifacts')
    await files.getByRole('button',{name:'预览',exact:true}).click()
    const artifactName=await files.locator('.artifact > span').innerText()
    const dialog=page.getByRole('dialog',{name:artifactName})
    await dialog.waitFor()
    await page.waitForFunction(()=>document.querySelector('.artifact-preview-body img')?.naturalWidth > 0)
    await page.waitForFunction(()=>!document.querySelector('.dialog-fade-enter-active'))
    await page.screenshot({path:path.join(root,'.cache/bundled-tools.png')})
    await dialog.getByRole('button',{name:'Close this dialog'}).click()
    await files.getByRole('button',{name:'下载',exact:true}).click()
    const download=await application.evaluate(async () => {
      for (let count=0;count<100;count++) {
        if (globalThis.ravenToolDownload?.state === 'completed') return globalThis.ravenToolDownload
        await new Promise(resolve=>setTimeout(resolve,100))
      }
      return globalThis.ravenToolDownload
    })
    assert.equal(download?.state,'completed')
    assert.ok(download.name.endsWith('.png'))
    assert.deepEqual((await fs.readFile(path.join(profile,'chart.png'))).subarray(0,8),Buffer.from([137,80,78,71,13,10,26,10]))
    await page.reload()
    await page.locator('.message-artifacts').getByRole('button',{name:'预览',exact:true}).waitFor()
    await page.getByRole('button',{name:'＋ 新建对话',exact:true}).click()
    await page.locator('.conversation-row').first().waitFor()
    // Revisit the older row and prove accepted input moves it without a navigation refresh.
    await page.locator('.conversation-row').last().locator('.item').click()
    await page.locator('.composer textarea').fill('最终文件验证')
    await page.getByRole('button',{name:'发送消息',exact:true}).click()
    await page.waitForFunction(()=>document.querySelector('.conversation-row')?.classList.contains('active'))
    await page.getByText('最终文件已生成。',{exact:true}).waitFor({timeout:45000})
    const finalFiles=page.locator('.message.assistant').last().locator('.message-artifacts')
    assert.equal(await finalFiles.locator('.artifact').count(),1)
    await finalFiles.getByRole('button',{name:'预览',exact:true}).click()
    const markdown=page.getByRole('dialog',{name:'最终.md',exact:true})
    await markdown.getByRole('heading',{name:'最终文件',exact:true}).waitFor()
    assert.equal(await markdown.locator('strong').innerText(),'最终内容')
    assert.equal(await page.evaluate(()=>window.previewUnsafe),undefined)
    await page.setViewportSize({width:390,height:844})
    await page.evaluate(()=>document.documentElement.classList.add('dark'))
    if (!await markdown.isVisible()) await page.locator('.message.assistant').last().getByRole('button',{name:'预览',exact:true}).click()
    await page.getByRole('dialog',{name:'最终.md',exact:true}).getByRole('heading',{name:'最终文件',exact:true}).waitFor()
    await page.waitForFunction(()=>!document.querySelector('.dialog-fade-enter-active'))
    const bounds=await markdown.boundingBox()
    assert.ok(bounds.width<=390,JSON.stringify(bounds))
    assert.ok(bounds.y>=0 && bounds.y+bounds.height<=844,JSON.stringify(bounds))
    await markdown.getByRole('button',{name:'Close this dialog'}).click()
    await page.setViewportSize({width:1280,height:800})
    await page.reload()
    await page.getByText('最终文件已生成。',{exact:true}).waitFor()
    assert.equal(await page.locator('.message.assistant').last().locator('.artifact').count(),1)
    assert.deepEqual(errors,[])
    console.log('Bundled tools: activation, chart preview/download, immediate ordering, final file versions, safe Markdown, mobile dark preview and history passed')
  } finally {
    await application?.evaluate(({app})=>app.exit(0)).catch(()=>{})
    await application?.close().catch(()=>{})
    await new Promise(resolve=>server.close(resolve))
  }
}
main().catch(error=>{console.error(error);process.exitCode=1})
