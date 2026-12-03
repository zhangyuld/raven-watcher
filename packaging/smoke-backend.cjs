/** Verify the frozen backend and bundled tool interpreter independently of installed Python. */
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const path = require('node:path')
const fs = require('node:fs/promises')
const readline = require('node:readline')
const { createServer } = require('node:http')
const fixtures = require('./knowledge-fixtures.cjs')

const root = path.join(__dirname, '..')
const resources = path.join(__dirname, 'resources')
const python = path.join(resources, 'python/python.exe')
const directory = path.join(root, '.cache', `backend-smoke-${Date.now()}`)
const token = 'packaged-backend-smoke-only'

/** Run a source-free production backend and verify its private HTTP interface. */
async function main() {
  await fs.mkdir(directory, { recursive: true })
  const embeddings = createServer(async (request, response) => {
    let raw = ''; for await (const chunk of request) raw += chunk
    const body = JSON.parse(raw)
    if (request.url.endsWith('/chat/completions')) {
      const observed = body.messages.at(-1).role === 'tool'
      const delta = observed ? { content: '渡鸦使用 Vue3 [K1]。' } : { tool_calls: [{ index: 0, id: 'frozen-knowledge', type: 'function', function: { name: 'knowledge_search', arguments: '{"query":"渡鸦 Vue3"}' } }] }
      response.setHeader('Content-Type', 'text/event-stream')
      response.end('data: ' + JSON.stringify({ choices: [{ delta, finish_reason: observed ? 'stop' : 'tool_calls' }] }) + '\n\ndata: [DONE]\n\n')
      return
    }
    response.setHeader('Content-Type', 'application/json')
    response.end(JSON.stringify({ data: body.input.map((_value, index) => ({ index, embedding: [1, 0, 0] })) }))
  })
  await new Promise(resolve => embeddings.listen(0, '127.0.0.1', resolve))
  const backend = spawn(path.join(resources, 'backend/agent-backend.exe'), ['--data-dir', directory, '--resources', root, '--tool-python', python], { cwd: directory, windowsHide: true, env: { ...process.env, AGENT_SESSION_TOKEN: token }, stdio: ['pipe', 'pipe', 'pipe'] })
  let diagnostic = ''
  backend.stderr.on('data', chunk => { diagnostic += chunk })
  try {
    const port = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`Frozen backend timed out: ${diagnostic}`)), 20000)
      backend.once('exit', code => { clearTimeout(timer); reject(new Error(`Frozen backend exited ${code}: ${diagnostic}`)) })
      backend.once('error', reject)
      const lines = readline.createInterface({ input: backend.stdout })
      lines.on('line', line => { const message = JSON.parse(line); if (message.event === 'bound') { clearTimeout(timer); resolve(message.port) } })
    })
    const base = `http://127.0.0.1:${port}`
    const headers = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' }
    for (let attempt = 0; attempt < 50; attempt++) {
      try { if ((await fetch(base + '/health', { headers })).ok) break } catch { /* Wait for startup. */ }
      await new Promise(resolve => setTimeout(resolve, 100))
    }
    assert.equal((await fetch(base + '/health')).status, 401)
    assert.equal((await fetch(base + '/health', { headers })).status, 200)
    assert.match(await (await fetch(base + '/')).text(), /渡鸦/)
    const settings = await (await fetch(base + '/settings', { headers })).json()
    assert.equal(settings.persona.assistant_name, '渡鸦')
    const skills = await (await fetch(base + '/skills', { headers })).json()
    assert.ok(skills.some(skill => skill.id === 'task-planning'))
    /** Assert every knowledge response so failed parsers cannot silently pass the smoke. */
    async function knowledgeRequest(route, method = 'GET', body) {
      const response = await fetch(base + route, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) })
      assert.ok(response.ok, await response.clone().text())
      return response.json()
    }
    await knowledgeRequest('/connections/default', 'PUT', { connection: { id: 'default', name: 'Frozen embedding', base_url: `http://127.0.0.1:${embeddings.address().port}/v1`, model: 'chat', timeout: 30 } })
    await knowledgeRequest('/session/credential', 'PUT', { connection_id: 'default', api_key: 'frozen-test-only' })
    await knowledgeRequest('/knowledge/embedding', 'PUT', { connection_id: 'default', model: 'embed-3', consent: true })
    const library = await knowledgeRequest('/knowledge/libraries', 'POST', { name: '冻结后端资料' })
    for (const fixture of fixtures) {
      const upload = new FormData(); upload.append('file', new Blob([fixture.data]), fixture.name)
      const response = await fetch(base + `/knowledge/libraries/${library.id}/documents`, { method: 'POST', headers: { Authorization: headers.Authorization }, body: upload })
      assert.ok(response.ok, await response.clone().text())
      const { job } = await response.json()
      let current
      for (let attempt = 0; attempt < 100; attempt++) {
        current = (await knowledgeRequest(`/knowledge/libraries/${library.id}/jobs`)).find(item => item.id === job.id)
        if (!['pending', 'running'].includes(current.status)) break
        await new Promise(resolve => setTimeout(resolve, 100))
      }
      assert.equal(current.status, 'completed', `${fixture.name}: ${current.error}`)
      const preview = await knowledgeRequest(`/knowledge/documents/${job.document_id}/preview`)
      assert.ok(preview.available && preview.sections.length)
    }
    const conversation = await knowledgeRequest('/conversations', 'POST', { title: '冻结 RAG' })
    const run = await knowledgeRequest('/runs', 'POST', { conversation_id: conversation.id, text: '渡鸦使用什么框架', knowledge_ids: [library.id] })
    const events = await (await fetch(base + `/runs/${run.id}/events`, { headers })).text()
    assert.match(events, /"type": "citations"/)
    assert.match(events, /"status": "completed"/)
    const history = await knowledgeRequest(`/conversations/${conversation.id}/messages`)
    assert.equal(new Set(history.items.at(-1).citations.map(item => item.document_id)).size, 4)
    const searchStatus = await new Promise((resolve, reject) => {
      const child = spawn(path.join(resources, 'backend/search/agent-search.exe'), ['--check'], { cwd: directory, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'], env: { SystemRoot: process.env.SystemRoot, PATH: '' } })
      let output = '', error = ''
      child.stdout.on('data', chunk => { output += chunk }); child.stderr.on('data', chunk => { error += chunk })
      child.once('error', reject)
      child.once('exit', code => code === 0 ? resolve(JSON.parse(output)) : reject(new Error(`Search worker exited ${code}: ${error}`)))
    })
    assert.equal(searchStatus.status, 'ready')
    await fs.writeFile(path.join(directory, 'echo.py'), 'def main(params):\n    return {"echo": params["text"]}\n')
    const result = await new Promise((resolve, reject) => {
      const child = spawn(python, ['-I', '-S', path.join(root, 'tools/runner.py'), path.join(directory, 'echo.py')], { cwd: directory, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true, env: { SystemRoot: process.env.SystemRoot, PATH: '' } })
      let output = ''
      child.stdout.on('data', chunk => { output += chunk })
      child.once('error', reject)
      child.once('exit', code => code === 0 ? resolve(JSON.parse(output)) : reject(new Error(`Tool interpreter exited ${code}`)))
      child.stdin.end(JSON.stringify({ text: '独立解释器' }))
    })
    assert.equal(result.echo, '独立解释器')
    const exited = new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Backend did not shut down after parent pipe closed')), 8000)
      backend.once('exit', code => { clearTimeout(timer); resolve(code) })
    })
    backend.stdin.end('q')
    assert.equal(await exited, 0)
    console.log('Frozen backend smoke passed: auth, static UI, SQLite vector extension, embedding HTTP, MD/TXT/PDF/DOCX indexing/preview, skills, standalone interpreter and graceful exit.')
  } finally { if (backend.exitCode === null) backend.kill(); await new Promise(resolve => embeddings.close(resolve)) }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
