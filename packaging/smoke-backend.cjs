/** Verify the packaged source backend and editable tools with the initialized Python environment. */
const assert = require('node:assert/strict')
const { spawn, execFileSync } = require('node:child_process')
const path = require('node:path')
const { existsSync } = require('node:fs')
const fs = require('node:fs/promises')
const readline = require('node:readline')
const { createServer } = require('node:http')
const fixtures = require('./knowledge-fixtures.cjs')
const { preparePython } = require('./python-runtime.cjs')

const root = path.join(__dirname, '..')
const version = require('../package.json').version
const installerResources = path.join(root, '.cache', 'wails-host-package', version, 'resources')
const resources = process.env.RAVEN_PACKAGED_RESOURCES || (existsSync(installerResources)
  ? installerResources
  : path.join(root, 'release', 'wails-host', version, 'win-unpacked', 'resources'))
const directory = path.join(root, '.cache', `backend-smoke-${Date.now()}`)
const token = 'packaged-backend-smoke-only'

/** Run the packaged source backend through the installed host's Python entry point. */
async function main() {
  const backendRoot = path.join(resources, 'backend')
  assert.ok(existsSync(path.join(backendRoot, 'app', 'main.py')), 'Build the Windows host release before running the packaged smoke test')
  assert.ok(!existsSync(path.join(backendRoot, 'agent-backend.exe')))
  assert.ok(!existsSync(path.join(resources, 'knowledge', 'user')))
  assert.ok(!existsSync(path.join(resources, 'outputs')))
  assert.ok(existsSync(path.join(resources, 'skills', 'task-planning', 'SKILL.md')))
  await fs.mkdir(directory, { recursive: true })
  const python = await preparePython({ resources, directory })
  const oldPipIndex = process.env.PIP_NO_INDEX
  try {
    process.env.PIP_NO_INDEX = '1'
    assert.equal(await preparePython({ resources, directory, selected: path.join(directory, 'missing-python.exe'),
      fetcher: async () => assert.fail('Ready environment must not download Python'),
    }), python)
  } finally {
    if (oldPipIndex === undefined) delete process.env.PIP_NO_INDEX
    else process.env.PIP_NO_INDEX = oldPipIndex
  }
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
  const backend = spawn(python, ['-E', '-s', '-B', '-X', 'utf8', '-u', '-m', 'app.main', '--data-dir', directory, '--resources', resources, '--tool-python', python], { cwd: backendRoot, windowsHide: true, env: { ...process.env, AGENT_SESSION_TOKEN: token }, stdio: ['pipe', 'pipe', 'pipe'] })
  let diagnostic = ''
  backend.stderr.on('data', chunk => { diagnostic += chunk })
  try {
    const port = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`Packaged backend timed out: ${diagnostic}`)), 20000)
      backend.once('exit', code => { clearTimeout(timer); reject(new Error(`Packaged backend exited ${code}: ${diagnostic}`)) })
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
    assert.equal(settings.persona.assistant_name, '希灵使徒')
    const skills = await (await fetch(base + '/skills', { headers })).json()
    assert.ok(skills.some(skill => skill.id === 'task-planning'))
    /** Assert every knowledge response so failed parsers cannot silently pass the smoke. */
    async function knowledgeRequest(route, method = 'GET', body) {
      const response = await fetch(base + route, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) })
      assert.ok(response.ok, await response.clone().text())
      return response.json()
    }
    await knowledgeRequest('/connections/default', 'PUT', { connection: { id: 'default', name: 'Packaged embedding', base_url: `http://127.0.0.1:${embeddings.address().port}/v1`, model: 'chat', timeout: 30 } })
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
      const child = spawn(python, ['-I', '-B', path.join(backendRoot, 'app/modules/web/worker.py'), '--check'], { cwd: directory, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'], env: { SystemRoot: process.env.SystemRoot, PATH: '' } })
      let output = '', error = ''
      child.stdout.on('data', chunk => { output += chunk }); child.stderr.on('data', chunk => { error += chunk })
      child.once('error', reject)
      child.once('exit', code => code === 0 ? resolve(JSON.parse(output)) : reject(new Error(`Search worker exited ${code}: ${error}`)))
    })
    assert.equal(searchStatus.status, 'ready')
    const pdf = fixtures.find(fixture => fixture.name.endsWith('.pdf'))
    await fs.writeFile(path.join(directory, pdf.name), pdf.data)
    const document = JSON.parse(execFileSync(python, ['-I', '-S', '-X', 'utf8', path.join(resources, 'tools/bundled_runner.py'),
      'read_document.py', path.join(path.dirname(python), '..', 'Lib/site-packages')], {
      cwd: directory, windowsHide: true, encoding: 'utf8', input: JSON.stringify({ path: pdf.name }),
      env: { ...process.env, RAVEN_WORKSPACE: directory },
    }))
    assert.match(document.text, /Raven Vue3 PDF knowledge/)
    await fs.writeFile(path.join(directory, 'echo.py'), 'def main(params):\n    return {"echo": params["text"]}\n')
    const result = await new Promise((resolve, reject) => {
      const child = spawn(python, ['-I', '-S', path.join(resources, 'tools/runner.py'), path.join(directory, 'echo.py')], { cwd: directory, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true, env: { SystemRoot: process.env.SystemRoot, PATH: '' } })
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
    const siteArchive = path.join(directory, 'snapshot.zip')
    const restored = path.join(directory, 'restored')
    /** Exercise the same JSON backup protocol that the Go host uses. */
    const siteData = request => JSON.parse(execFileSync(python, ['-I', '-B', '-X', 'utf8', path.join(backendRoot, 'app/infrastructure/portable_data.py')], {
      cwd: directory, windowsHide: true, encoding: 'utf8', input: JSON.stringify(request),
    }))
    assert.equal(siteData({ action: 'snapshot', source: directory, output: siteArchive }).ok, true)
    assert.equal(siteData({ action: 'stage', archive: siteArchive, destination: restored, credentials: {}, final_root: restored }).ok, true)
    assert.ok(existsSync(path.join(restored, 'raven-watcher.sqlite3')))
    console.log('Packaged backend smoke passed: dependency setup and offline reuse, auth, static UI, SQLite vectors, document indexing/preview, skills, search worker, isolated tools, graceful exit and site backup/restore.')
  } finally { if (backend.exitCode === null) backend.kill(); await new Promise(resolve => embeddings.close(resolve)) }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
