/** Check local launcher readiness without creating a public tunnel or reading real credentials. */
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { spawn } from 'node:child_process'
import { mkdir, mkdtemp, rm, rmdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { parseQuickOptions } from '../tunnel/start-quick.mjs'

const root = fileURLToPath(new URL('../', import.meta.url))
/** Run the launcher with a synthetic gateway and isolated profile. @param {string} appData @param {number} [port] @returns {Promise<{code:number,output:string}>} */
async function check(appData, port) {
  const args = [path.join(root, 'tunnel/start-quick.mjs'), '--check', '--cloudflared', process.execPath]
  if (port !== undefined) args.push('--port', String(port))
  const child = spawn(process.execPath, args, { cwd: root, env: { ...process.env, APPDATA: appData }, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] })
  let output = ''
  child.stdout.on('data', value => { output += value }); child.stderr.on('data', value => { output += value })
  return new Promise((resolve, reject) => { child.once('error', reject); child.once('close', code => resolve({ code, output })) })
}

let ready = true
let appData
const server = createServer((_req, res) => { res.writeHead(ready ? 401 : 200, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(ready ? { detail: '请登录渡鸦' } : { arbitrary: true })) })
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
try {
  assert.throws(() => parseQuickOptions(['--port', '0']))
  assert.throws(() => parseQuickOptions(['--cloudflared']))
  const port = server.address().port
  const cache = path.join(root, '.cache')
  await mkdir(cache, { recursive: true })
  appData = await mkdtemp(path.join(cache, 'quick-profile-'))
  const oldRoot = path.join(appData, 'Raven-Watcher')
  const electronRoot = path.join(oldRoot, 'Raven-Watcher-electron')
  await mkdir(electronRoot, { recursive: true })
  const otherPort = port === 1024 ? 1025 : 1024
  await writeFile(path.join(oldRoot, 'remote-access.json'), JSON.stringify({ port: otherPort }))
  await writeFile(path.join(electronRoot, 'remote-access.json'), JSON.stringify({ port }))
  const success = await check(appData)
  assert.equal(success.code, 0, success.output)
  assert.ok(success.output.includes('检查通过'))
  assert.ok(success.output.includes(`127.0.0.1:${port}`))
  ready = false
  const failure = await check(appData, port)
  assert.equal(failure.code, 1)
  assert.ok(failure.output.includes('浏览器入口未就绪'))
  console.log('Quick launcher passed: port validation, explicit executable path, local gateway verification and nonpublishing check mode.')
} finally {
  server.closeAllConnections()
  await new Promise(resolve => server.close(resolve))
  if (appData) {
    const oldRoot = path.join(appData, 'Raven-Watcher')
    const electronRoot = path.join(oldRoot, 'Raven-Watcher-electron')
    await rm(path.join(electronRoot, 'remote-access.json'), { force: true })
    await rm(path.join(oldRoot, 'remote-access.json'), { force: true })
    await rmdir(electronRoot).catch(error => { if (error.code !== 'ENOENT') throw error })
    await rmdir(oldRoot).catch(error => { if (error.code !== 'ENOENT') throw error })
    await rmdir(appData)
  }
}
