/** Lazily owned Python processes keep every account's repositories and keys independent. */
const { spawn } = require('node:child_process')
const { randomBytes } = require('node:crypto')
const readline = require('node:readline')
const path = require('node:path')

/** @param {{resources:string,runtimeSources?:string,python:string,packaged:boolean,version:string,origin:()=>string,directory:(id:string)=>string,restore:(host:object)=>Promise<void>}} options @returns {object} */
function createAccountHosts(options) {
  const hosts = new Map()
  const blocked = new Set()
  let closing = false
  /** Start at most one process per account even when several phones log in together. @param {string} id @returns {Promise<object>} */
  async function start(id) {
    if (options.canStart && !options.canStart()) throw new Error('开发服务正在安全重启，请稍后重试')
    const directory = options.directory(id), token = randomBytes(32).toString('hex')
    const executable = options.packaged ? path.join(options.resources, 'backend', 'agent-backend.exe') : options.python
    const child = spawn(executable, [...(!options.packaged ? ['-m', 'app.main'] : []), '--data-dir', directory, '--resources', options.resources, '--tool-python', options.python, '--dev-origin', options.origin(),
      ...(options.runtimeSources ? ['--runtime-sources', options.runtimeSources] : []),
    ], {
      cwd: options.packaged ? options.resources : path.join(options.resources, 'backend'),
      env: { ...process.env, AGENT_SESSION_TOKEN: token, ...(options.registry ? { RAVEN_ACCOUNT_REGISTRY: options.registry, RAVEN_ACCOUNT_ID: id } : {}), RAVEN_DIAGNOSTIC_ROOT: options.diagnostics ? path.dirname(options.diagnostics.folder) : directory, RAVEN_DESKTOP_EVENTS: options.taskNotice ? '1' : '0', PYTHONUTF8: '1', PYTHONUNBUFFERED: '1' }, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'],
    })
    if (options.diagnostics) options.diagnostics.attach(child, { accountId: id }); else child.stderr.resume();
    child.on('exit', (code, signal) => options.diagnostics?.write(closing || blocked.has(id) ? 'account_backend_expected_exit' : 'account_backend_unexpected_exit', { accountId: id, backendPid: child.pid, code, signal })); child.stdin.on('error', () => {})
    const host = { directory, child, warnings: {}, runtime: null }
    try {
      const port = await new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('账户服务启动超时')), 30000)
        const lines = readline.createInterface({ input: child.stdout })
        const fail = () => { clearTimeout(timer); reject(new Error('账户服务启动失败')) }
        child.once('error', fail); child.once('exit', fail)
        lines.on('line', line => {
          try {
            const v = JSON.parse(line)
            if (v.event === 'bound') { clearTimeout(timer); resolve(v.port) }
            if (v.event === 'task-notice') options.taskNotice?.(id, v)
          } catch { /* Ignore non-protocol output. */ }
        })
      })
      host.runtime = { baseUrl: `http://127.0.0.1:${port}`, token, version: options.version }
      for (let attempt = 0; ; attempt++) {
        try { const r = await fetch(host.runtime.baseUrl + '/health', { headers: { Authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(1500) }); if (r.ok) break } catch {}
        if (attempt >= 100 || child.exitCode !== null) throw new Error('账户服务未能就绪')
        await new Promise(resolve => setTimeout(resolve, 150))
      }
      await options.restore(host)
      return host
    } catch (error) { child.kill(); throw error }
  }
  /** @param {string} id @returns {Promise<object>} */
  async function get(id) {
    if (closing || blocked.has(id)) throw new Error('账户服务正在停止')
    if (!hosts.has(id)) hosts.set(id, start(id).catch(error => { hosts.delete(id); throw error }))
    const pending = hosts.get(id), host = await pending
    if (closing || blocked.has(id)) throw new Error('账户服务正在停止')
    if (host.child && (host.child.exitCode !== null || host.child.signalCode !== null)) {
      if (hosts.get(id) === pending) hosts.delete(id)
      return get(id)
    }
    return host
  }
  /** Wait until the backend no longer holds its database open. */
  async function stop(pending) {
      const host = await pending, child = host.child
      if (!child || child.exitCode !== null || child.signalCode !== null) return
      const ended = new Promise(resolve => child.once('exit', resolve))
      child.stdin.end('q')
      const graceful = await Promise.race([ended.then(() => true), new Promise(resolve => setTimeout(() => resolve(false), 7000))])
      if (!graceful) {
        if (process.platform === 'win32') await new Promise(resolve => { const killer = spawn('taskkill', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' }); killer.once('exit', resolve); killer.once('error', resolve) })
        else child.kill('SIGKILL')
        if (!await Promise.race([ended.then(() => true), new Promise(resolve => setTimeout(() => resolve(false), 3000))])) throw new Error('账户服务仍在运行，未修改数据')
      }
  }
  /** Suspend one workspace until the registry operation has completed. */
  async function withStopped(id, action) {
    if (closing || blocked.has(id)) throw new Error('账户服务正在停止')
    blocked.add(id)
    try {
      return await action(async () => {
        const pending = hosts.get(id)
        if (pending) await stop(pending)
        hosts.delete(id)
      })
    } finally { blocked.delete(id) }
  }
  /** Drain every secondary process while keeping normal account switches non-destructive. */
  async function close() {
    closing = true
    await Promise.allSettled([...hosts.values()].map(stop))
    hosts.clear()
  }
  return { get, close, withStopped, all: () => Promise.all([...hosts.values()]), count: () => hosts.size, seed: (id, host) => hosts.set(id, Promise.resolve(host)) }
}
module.exports = { createAccountHosts }
