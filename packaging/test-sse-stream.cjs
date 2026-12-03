/** Exercise the production SSE decoder against actual fragmented, idle and unauthorized HTTP streams. */
const assert = require('node:assert/strict')
const { createServer } = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')

/** Heartbeats keep a slow response alive; cancellation closes only its observer connection. */
async function main() {
  let stalledClosed = false, abortedClosed = false, unauthorized = 0
  const server = createServer((request, response) => {
    if (request.url === '/html') { response.setHeader('Content-Type', 'text/html'); response.end('<html>proxy</html>'); return }
    if (request.url === '/unauthorized') { response.writeHead(401, { 'Content-Type': 'application/json' }); response.end('{"detail":"fixture denied"}'); return }
    response.setHeader('Content-Type', 'text/event-stream; charset=utf-8')
    response.write(': heartbeat\n\n')
    if (request.url === '/heartbeat') {
      const timer = setInterval(() => response.write(': heartbeat\n\n'), 50)
      const finish = setTimeout(() => {
        clearInterval(timer)
        const payload = Buffer.from('data: {"type":"text","text":"渡鸦"}\n\n')
        const split = payload.indexOf(Buffer.from('渡')) + 1
        response.write(payload.subarray(0, split))
        setTimeout(() => response.end(Buffer.concat([payload.subarray(split), Buffer.from('data: {"type":"done"}\n\n')])), 5)
      }, 900)
      response.on('close', () => { clearInterval(timer); clearTimeout(finish) })
    } else response.on('close', () => { if (request.url === '/stall') stalledClosed = true; else abortedClosed = true })
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    const baseUrl = `http://127.0.0.1:${server.address().port}`
    const source = await fs.readFile(path.join(__dirname, '../frontend/src/http/sse.ts'), 'utf8')
    const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
    const module = { exports: {} }
    vm.runInNewContext(code, { module, exports: module.exports, require: () => ({ getTransport: async () => ({ baseUrl, headers: {} }), responseError: async response => new Error((await response.json()).detail) }), fetch, AbortController, AbortSignal, TextDecoder, setTimeout, clearTimeout }, { filename: 'production-sse.cjs' })
    const stream = module.exports.streamEvents
    /** Bind a fresh observer and let each case set its expected timeout behavior. */
    const options = route => ({ path: route, signal: new AbortController().signal, onEvent: () => {}, isTerminal: event => event.type === 'done', unexpectedEndMessage: 'fixture idle', idleTimeoutMs: 300 })
    const events = []
    await stream({ ...options('/heartbeat'), onEvent: event => events.push(event) })
    assert.deepEqual(JSON.parse(JSON.stringify(events)), [{ type: 'text', text: '渡鸦' }, { type: 'done' }])
    await assert.rejects(stream({ ...options('/stall'), idleTimeoutMs: 70 }), /fixture idle|aborted/i)
    await assert.rejects(stream(options('/html')), /SSE/)
    await assert.rejects(stream({ ...options('/unauthorized'), onUnauthorized: () => unauthorized++ }), /fixture denied/)
    assert.equal(unauthorized, 1)
    const controller = new AbortController()
    const running = stream({ ...options('/abort'), signal: controller.signal })
    setTimeout(() => controller.abort(), 40)
    await assert.rejects(running, error => error.name === 'AbortError')
    await new Promise(resolve => setTimeout(resolve, 30))
    assert.ok(stalledClosed && abortedClosed)
    console.log('SSE transport passed: heartbeat-only thinking beyond idle window, fragmented UTF-8/events, idle timeout, content-type validation, auth expiry and observer abort.')
  } finally { server.closeAllConnections(); await new Promise(resolve => server.close(resolve)) }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
