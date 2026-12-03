/** Check local launcher readiness without creating a public tunnel or reading real credentials. */
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { spawn } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { parseQuickOptions } from '../tunnel/start-quick.mjs'

const root = fileURLToPath(new URL('../', import.meta.url))
/** Run only the launcher's nonpublishing readiness check against a synthetic loopback gateway. @param {number} port @returns {Promise<{code:number,output:string}>} */
async function check(port) {
  const child = spawn(process.execPath, [path.join(root, 'tunnel/start-quick.mjs'), '--check', '--port', String(port), '--cloudflared', process.execPath], { cwd: root, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] })
  let output = ''
  child.stdout.on('data', value => { output += value }); child.stderr.on('data', value => { output += value })
  return new Promise((resolve, reject) => { child.once('error', reject); child.once('close', code => resolve({ code, output })) })
}

let ready = true
const server = createServer((_req, res) => { res.writeHead(ready ? 401 : 200, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(ready ? { detail: '请登录渡鸦' } : { arbitrary: true })) })
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
try {
  assert.throws(() => parseQuickOptions(['--port', '0']))
  assert.throws(() => parseQuickOptions(['--cloudflared']))
  const port = server.address().port
  const success = await check(port)
  assert.equal(success.code, 0, success.output)
  assert.ok(success.output.includes('检查通过'))
  assert.ok(success.output.includes(`127.0.0.1:${port}`))
  ready = false
  const failure = await check(port)
  assert.equal(failure.code, 1)
  assert.ok(failure.output.includes('浏览器入口未就绪'))
  console.log('Quick launcher passed: port validation, explicit executable path, local gateway verification and nonpublishing check mode.')
} finally { server.closeAllConnections(); await new Promise(resolve => server.close(resolve)) }
