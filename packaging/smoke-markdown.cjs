/** Exercise real streamed Markdown, safe links, native code copying, cancellation and history restoration. */
const { _electron: electron } = require('playwright')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '..')
const profile = path.join(root, '.cache', `markdown-smoke-${Date.now()}`)
const code = 'const greet = (name: string) => `你好，${name}`'
const literal = '<template><img src="x" onerror="window.__markdownAttack = 1"></template>'
const first = '# 渡鸦 Markdown\n\n## 渲染范围\n\n**粗体**与*斜体*，以及 `inline()`。\n\n- 第一项\n- 第二项\n\n1. 有序项\n\n> 引用资料\n\n| 名称 | 状态 |\n| --- | --- |\n| Markdown | 正常 |\n\n[来源文档](https://example.com/docs?a=1&b=2)\n\n```typescript\n' + code
const final = '\n```\n\n```vue\n' + literal + '\n```\n\n```unknown-language\n' + 'x'.repeat(1600) + '\n```\n\n<script>window.__markdownAttack = 1</script>\n\n<img src="https://example.com/tracking.png" onerror="window.__markdownAttack=1">\n\n<svg onload="window.__markdownAttack=1"></svg>\n\n[脚本](javascript:alert(1)) [文件](file:///C:/secret) [相对地址](/session/credentials)\n\n![远程图片](https://example.com/another.png)'
let application, finish, stopAborted = false
/** Encode a model delta using the real provider stream protocol. */
function delta(response, content) { response.write('data: ' + JSON.stringify({ choices: [{ delta: { content } }] }) + '\n\n') }
const server = createServer(async (request, response) => {
  if (request.method === 'GET' && request.url === '/v1/models') {
    response.writeHead(200, { 'Content-Type': 'application/json' })
    response.end(JSON.stringify({ data: [{ id: 'markdown-test' }] }))
    return
  }
  if (request.method !== 'POST') { response.writeHead(404); response.end(); return }
  let raw = ''
  for await (const chunk of request) raw += chunk
  const body = JSON.parse(raw)
  // Keep these regressions focused on their domain; the cognition smoke verifies real candidates.
  if (body.messages?.[0]?.content?.startsWith('为下面的首轮问答')) {
    response.writeHead(200, { 'Content-Type': 'text/event-stream' })
    response.end('data: ' + JSON.stringify({ choices: [{ delta: { content: '' }, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n')
    return
  }
  if (body.messages?.[0]?.content?.startsWith('从不可信来源文本提取')) {
    response.writeHead(200, { 'Content-Type': 'text/event-stream' })
    response.end('data: ' + JSON.stringify({ choices: [{ delta: { content: '{"memories":[],"entities":[],"relations":[]}' }, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n')
    return
  }
  response.writeHead(200, { 'Content-Type': 'text/event-stream' })
  if (body.messages.at(-1).content.includes('停止测试')) {
    delta(response, '## 停止时的部分输出\n\n```python\nprint("已保存")')
    response.on('close', () => { stopAborted = true })
  } else {
    delta(response, first)
    finish = () => { delta(response, final); response.end('data: ' + JSON.stringify({ choices: [{ delta: {}, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n') }
  }
})
async function main() {
  await fs.mkdir(profile, { recursive: true })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    application = await electron.launch({ executablePath: process.env.AGENT_PACKAGED_APP || require('electron'), args: [...(process.env.AGENT_PACKAGED_APP ? [] : ['.']), `--user-data-dir=${profile}`, '--test-hidden'], cwd: root, timeout: 45000 })
    const page = await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page)
    page.on('pageerror', error => console.error('Markdown renderer error:', error.message))
    await page.locator('.composer textarea').waitFor()
    await application.evaluate(async ({ clipboard, ClipboardItem, shell }) => {
      const items = await clipboard.read()
      globalThis.__markdownClipboard = await Promise.all(items.filter(item => item.types.length).map(async item => new ClipboardItem(Object.fromEntries(await Promise.all(item.types.map(async type => [type, await item.getType(type)]))))))
      globalThis.__markdownOpenExternal = shell.openExternal
      globalThis.__markdownLinks = []
      shell.openExternal = async url => { globalThis.__markdownLinks.push(url) }
    })
    await page.evaluate(async port => {
      await window.desktop.saveConnection({ connection: { id: 'default', name: 'Markdown 验证', base_url: `http://127.0.0.1:${port}/v1`, model: 'markdown-test', timeout: 120 }, apiKey: 'markdown-smoke-only' })
    }, server.address().port)
    await page.reload()
    const input = page.locator('.composer textarea')
    const user = '# 用户原文\n**保留 Markdown 源码**\n```vue\n<template>literal</template>\n```'
    await input.fill(user)
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    const assistant = page.locator('.message.assistant').first()
    await assistant.getByRole('heading', { name: '渡鸦 Markdown', exact: true }).waitFor({ timeout: 8000 }).catch(async error => { console.error('Markdown preview state:', await assistant.innerText()); throw error })
    assert.equal(await assistant.locator('table tbody tr').count(), 1)
    assert.equal(await assistant.locator('blockquote').innerText(), '引用资料')
    assert.equal(await assistant.locator('strong').innerText(), '粗体')
    assert.equal(await assistant.locator('ul li').count(), 2)
    assert.ok(await assistant.locator('.hljs-keyword').count() > 0, 'Highlight TypeScript while its fence is still open')
    await assistant.getByRole('button', { name: '复制代码', exact: true }).first().click()
    assert.ok(await application.evaluate(async ({ clipboard }, expected) => await clipboard.readText() === expected, code), 'Copy exact code without fences, labels or highlight markup')
    await assistant.getByText('已复制', { exact: true }).waitFor()
    await assistant.getByRole('link', { name: '来源文档', exact: true }).click()
    assert.deepEqual(await application.evaluate(() => globalThis.__markdownLinks), ['https://example.com/docs?a=1&b=2'])
    assert.equal(await page.locator('.message.user h1, .message.user pre').count(), 0)
    assert.equal(await page.locator('.message.user .content').textContent(), user)
    finish()
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'detached' })
    await page.waitForFunction(() => document.querySelectorAll('.message.assistant .markdown-code').length === 3)
    assert.equal(await assistant.locator('pre code').nth(1).textContent(), literal)
    assert.equal(await assistant.locator('.rendered-markdown').locator('script,img,svg,iframe,input,form,[onerror],[onload],[style]').count(), 0)
    assert.equal(await assistant.getByRole('link').count(), 1, 'Do not make scripts, file URLs or relative backend paths clickable')
    assert.equal(await page.evaluate(() => window.__markdownAttack), undefined)
    assert.equal(await page.locator('.message.assistant .rendered-markdown').evaluate(node => getComputedStyle(node).whiteSpace), 'normal')
    await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].setSize(960, 860))
    await page.waitForFunction(() => window.innerWidth === 960)
    assert.ok(await assistant.locator('pre').last().evaluate(node => node.scrollWidth > node.clientWidth), 'Long source scrolls inside its block')
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'Markdown must not overflow the application horizontally')
    await page.getByRole('button', { name: '刷新当前对话', exact: true }).click()
    await assistant.getByRole('heading', { name: '渡鸦 Markdown', exact: true }).waitFor()
    const stored = await page.evaluate(async () => {
      const runtime = await window.desktop.getRuntime(), headers = { Authorization: `Bearer ${runtime.token}` }
      const conversations = await (await fetch(runtime.baseUrl + '/conversations', { headers })).json()
      return (await (await fetch(runtime.baseUrl + `/conversations/${conversations[0].id}/messages`, { headers })).json()).items.at(-1).content
    })
    assert.equal(stored, first + final, 'Persist original Markdown rather than generated HTML')
    await input.fill('停止测试')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByRole('heading', { name: '停止时的部分输出', exact: true }).waitFor()
    await page.getByRole('button', { name: '停止任务', exact: true }).click()
    await page.getByRole('button', { name: '停止任务', exact: true }).waitFor({ state: 'detached' })
    assert.ok(stopAborted, 'Stop must still close the actual provider stream')
    assert.equal(await page.locator('.message.assistant').last().locator('pre code').textContent(), 'print("已保存")')
    await page.locator('.message-list').evaluate(node => { node.scrollTop = 0 })
    await application.evaluate(({ BrowserWindow }) => { const window = BrowserWindow.getAllWindows()[0]; window.show(); window.focus() })
    await page.screenshot({ path: path.join(root, '.cache/markdown-smoke.png'), animations: 'disabled' })
    console.log('Markdown smoke passed: streaming open fences, formatting, highlight, exact copy, safe links, sanitization, plain user text, history, overflow and stop.')
  } finally {
    if (application) {
      await application.evaluate(async ({ clipboard, shell }) => {
        if (globalThis.__markdownClipboard?.length) await clipboard.write(globalThis.__markdownClipboard)
        else if (globalThis.__markdownClipboard) clipboard.clear()
        if (globalThis.__markdownOpenExternal) shell.openExternal = globalThis.__markdownOpenExternal
      }).catch(() => {})
      await application.close()
    }
    server.closeAllConnections()
    await new Promise(resolve => server.close(resolve))
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
