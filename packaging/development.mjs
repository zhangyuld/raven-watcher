/** Own the Vite server, watched Electron process and graceful development lifecycle. */
import { spawn } from 'node:child_process'
import { watchSources } from './source-watcher.mjs'
import path from 'node:path'
import readline from 'node:readline'
import net from 'node:net'
import os from 'node:os'
import { randomUUID } from 'node:crypto'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'

const require = createRequire(import.meta.url)
const { createDiagnostics } = require('../desktop/diagnostics.cjs')
const { mainDataDirectory } = require('../desktop/data-paths.cjs')
const projectRoot = fileURLToPath(new URL('../', import.meta.url))

/** @typedef {{type: string, url?: string, child?: import('node:child_process').ChildProcess, pid?: number, backendPid?: number, backendUrl?: string, rendererUrl?: string}} DevelopmentEvent */
/** @typedef {{root?: string, args?: string[], onEvent?: (event: DevelopmentEvent) => void}} DevelopmentOptions */
/** @typedef {{child: import('node:child_process').ChildProcess, exited: Promise<number>, control?: import('node:net').Socket, quitRequested?: boolean}} DesktopProcess */
/** @typedef {{url: string, closed: Promise<number>, close: (code?: number) => Promise<void>, restart: () => Promise<void>}} DevelopmentSession */

/** Force only the process tree created by this controller after its graceful deadline. @param {import('node:child_process').ChildProcess} child */
async function forceStop(child) {
  if (child.exitCode !== null || child.signalCode !== null || !child.pid) return
  if (process.platform === 'win32') {
    await new Promise(resolve => {
      const killer = spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' })
      killer.once('error', resolve); killer.once('exit', resolve)
    })
  } else {
    try { process.kill(-child.pid, 'SIGKILL') } catch { child.kill('SIGKILL') }
  }
}

/** Start Vite before Electron; retain desktop ownership of Python and encrypted credentials. @param {DevelopmentOptions} [options] @returns {Promise<DevelopmentSession>} */
export async function startDevelopment(options = {}) {
  const root = options.root ?? projectRoot
  const argument = (options.args ?? []).find(value => value.startsWith('--user-data-dir='))
  const dataRoot = argument ? path.resolve(root, argument.slice('--user-data-dir='.length)) : mainDataDirectory(process.env.APPDATA || process.env.XDG_CONFIG_HOME || path.join(os.homedir(), '.config'))
  const diagnostics = createDiagnostics({ directory: dataRoot, component: 'development' })
  diagnostics.write('supervisor_started')
  const changes = new Map(), statusWaiters = new Map()
  let checking = false, deferred = false
  /** @type {import('vite').ViteDevServer | undefined} */
  let vite
  /** @type {DesktopProcess | undefined} */
  let desktop
  /** @type {{close: () => void}[]} */
  const watchers = []
  /** @type {ReturnType<typeof setTimeout> | undefined} */
  let debounce
  /** @type {Promise<void> | undefined} */
  let closing
  let stopping = false, restarting = false, pendingRestart = false
  /** @type {(code: number) => void} */
  let finish
  /** @type {Promise<number>} */
  const closed = new Promise(resolve => { finish = resolve })
  const pipeName = `raven-development-${process.pid}-${randomUUID()}`
  const controlPipe = process.platform === 'win32' ? `\\\\.\\pipe\\${pipeName}` : path.join(os.tmpdir(), pipeName + '.sock')
  const connections = new Set()
  const owner = net.createServer(socket => {
    connections.add(socket)
    socket.on('close', () => connections.delete(socket))
    socket.on('error', () => {})
    const hello = readline.createInterface({ input: socket })
    let authenticated = false
    hello.on('line', value => {
      if (!authenticated) {
        if (!desktop || value !== `hello ${desktop.child.pid}`) { socket.destroy(); return }
        authenticated = true; desktop.control = socket
        if (desktop.quitRequested || stopping) socket.end('quit\n')
        return
      }
      if (value.startsWith('restart-status ')) {
        try { const message = JSON.parse(value.slice('restart-status '.length)); const waiting = statusWaiters.get(message.id); if (waiting) { statusWaiters.delete(message.id); clearTimeout(waiting.timer); waiting.resolve(message) } } catch { /* Ignore malformed control messages. */ }
      }
    })
  })

  /** Publish lifecycle metadata without per-launch or provider credentials. @param {DevelopmentEvent} event */
  function emit(event) { options.onEvent?.(event) }

  /** Ask Electron to drain its backend, then use the bounded fallback if needed. @param {DesktopProcess | undefined} current */
  async function stopDesktop(current) {
    if (!current) return
    const { child, exited } = current
    if (child.exitCode !== null || child.signalCode !== null) return
    current.quitRequested = true
    current.control?.end('quit\n')
    let timeout
    const ended = await Promise.race([exited.then(() => true), new Promise(resolve => { timeout = setTimeout(() => resolve(false), 10000) })])
    clearTimeout(timeout)
    if (!ended) {
      diagnostics.write('desktop_shutdown_timeout', { childPid: child.pid })
      await forceStop(child)
      let forcedTimeout
      try { await Promise.race([exited, new Promise((_, reject) => { forcedTimeout = setTimeout(() => reject(new Error('无法结束开发桌面进程')), 3000) })]) }
      finally { clearTimeout(forcedTimeout) }
    }
  }

  /** Stop watchers, drain Electron/Python, then release Vite and its HMR socket. @param {number} [code] */
  function close(code = 0) {
    if (closing) return closing
    stopping = true
    diagnostics.write('supervisor_stopping', { code })
    for (const waiting of statusWaiters.values()) { clearTimeout(waiting.timer); waiting.resolve({ busy: true, reason: 'stopping' }) }; statusWaiters.clear()
    clearTimeout(debounce)
    for (const watcher of watchers) watcher.close()
    process.removeListener('SIGINT', interrupted)
    process.removeListener('SIGTERM', terminated)
    closing = (async () => {
      try { await stopDesktop(desktop) }
      catch (error) { console.error(`[dev] 桌面退出失败：${error.message}`); code = 1 }
      try {
        for (const connection of connections) connection.destroy()
        if (owner.listening) await new Promise(resolve => owner.close(resolve))
        await vite?.close()
      }
      catch (error) { console.error(`[dev] 服务退出清理失败：${error.message}`); code = 1 }
      finally { diagnostics.write('supervisor_closed', { code }); diagnostics.close(); emit({ type: 'closed' }); finish(code) }
    })()
    return closing
  }
  /** Ctrl+C uses the same ownership cleanup as tray exit. */
  function interrupted() { void close(0) }
  /** Supervisors can terminate the launcher without orphaning children. */
  function terminated() { void close(0) }

  /** Launch one process group with a private parent-ownership control pipe. */
  function launchDesktop() {
    const child = spawn(require('electron'), ['.', ...(options.args ?? [])], {
      cwd: root, detached: true, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'],
      env: { ...process.env, RAVEN_DEV_SERVER_URL: url, RAVEN_DEV_MANAGED: '1', RAVEN_DEV_CONTROL_PIPE: controlPipe },
    })
    /** @type {Promise<number>} */
    const exited = new Promise(resolve => {
      child.once('exit', (code, signal) => { const expected = stopping || restarting || desktop?.quitRequested; diagnostics.write(expected ? 'desktop_expected_exit' : 'desktop_unexpected_exit', { childPid: child.pid, code, signal }); resolve(code ?? 1); console.log(`[dev] Electron ${expected ? '按计划退出' : '意外退出'}（code=${code}, signal=${signal ?? 'none'}）`); emit({ type: 'desktop-exit', pid: child.pid }); if (!stopping && !restarting && desktop?.child === child) void close(code ?? 1) })
      child.once('error', error => { diagnostics.write('desktop_spawn_failed', { error }); console.error(`[dev] Electron 启动失败：${error.message}`); resolve(1); void close(1) })
    })
    desktop = { child, exited }
    child.stdin.on('error', () => {})
    child.stderr.pipe(process.stderr, { end: false })
    let errorLines = 0
    const errors = readline.createInterface({ input: child.stderr })
    errors.on('line', line => {
      if (++errorLines <= 200 && /^(?:[A-Za-z_][\w.]*?(?:Error|Exception):|\s+at\s|.*FATAL:)/.test(line)) diagnostics.write('desktop_stderr', { childPid: child.pid, text: /^[A-Za-z_][\w.]*?(?:Error|Exception):/.test(line) ? line.split(':')[0] : line })
    })
    const lines = readline.createInterface({ input: child.stdout })
    lines.on('line', line => {
      try {
        const message = JSON.parse(line)
        if (message.event === 'raven-dev-stopping') { if (message.reason === 'user_exit' || message.reason === 'development_stop_requested') desktop.quitRequested = true; diagnostics.write('desktop_shutdown_notice', { childPid: child.pid, reason: message.reason }); return }
        if (message.event === 'raven-dev-ready') { console.log(`[dev] Electron 已就绪（PID ${message.pid}）`); emit({ type: 'desktop-ready', pid: message.pid, backendPid: message.backendPid, backendUrl: message.backendUrl, rendererUrl: message.rendererUrl }); return }
      } catch { /* Ordinary Electron output is not lifecycle metadata. */ }
      console.log(line)
    })
    diagnostics.write('desktop_started', { childPid: child.pid })
    emit({ type: 'desktop-started', child, pid: child.pid })
  }

  /** Ask the owned Electron instance to reserve all idle account backends. */
  function activity() {
    return new Promise(resolve => {
      if (!desktop?.control || desktop.control.destroyed) { resolve({ busy: true, reason: 'control_not_ready' }); return }
      const id = randomUUID()
      const timer = setTimeout(() => { statusWaiters.delete(id); resolve({ busy: true, reason: 'activity_timeout' }) }, 4000)
      statusWaiters.set(id, { resolve, timer })
      desktop.control.write(`prepare-restart ${id}\n`)
    })
  }

  /** Restart only with an explicit reason and an idle acknowledgement; unknown status is deferred. */
  async function restart() {
    if (stopping) return
    if (restarting || checking) { pendingRestart = true; return }
    checking = true
    let status
    try { status = await activity() } finally { checking = false }
    if (stopping) return
    if (status.busy) {
      if (!deferred) { emit({ type: 'restart-deferred', reason: status.reason || 'active_tasks' }); diagnostics.write('restart_deferred', { reason: status.reason || 'active_tasks', activeTasks: status.active_tasks, changes: [...changes.values()] }); console.log('[dev] 已记录重启请求，等待查询、工具及后台任务结束；状态无法确认时不会强制重启。'); deferred = true }
      clearTimeout(debounce); debounce = setTimeout(() => { void restart() }, 1500)
      return
    }
    const files = [...changes.values()]; changes.clear()
    const reason = files.length ? 'file_content_changed' : 'manual_restart'
    restarting = true; pendingRestart = false; deferred = false
    diagnostics.write('restart_started', { reason, changes: files, childPid: desktop?.child.pid })
    console.log(files.length ? `[dev] 已确认任务结束，按文件变更计划重启：${files.map(item => item.path).join('、')}` : '[dev] 执行手动重启。')
    emit({ type: 'restarting', reason, changes: files })
    try {
      await stopDesktop(desktop)
      if (!stopping) launchDesktop()
    } catch (error) { diagnostics.write('restart_failed', { error }); console.error(`[dev] 重启失败：${error.message}`); void close(1) }
    finally { restarting = false; if ((pendingRestart || changes.size) && !stopping) scheduleRestart() }
  }

  /** Merge save bursts while retaining the actual changed paths and content fingerprints. */
  function scheduleRestart() { clearTimeout(debounce); debounce = setTimeout(() => { void restart() }, 350) }

  let url = ''
  process.on('SIGINT', interrupted); process.on('SIGTERM', terminated)
  try {
    await new Promise((resolve, reject) => { owner.once('error', reject); owner.listen(controlPipe, resolve) })
    if (stopping) { if (owner.listening) await new Promise(resolve => owner.close(resolve)); return { url, closed, close, restart } }
    vite = await createServer({ configFile: path.join(root, 'frontend/vite.config.ts'), mode: 'development', clearScreen: false, server: { host: '127.0.0.1', port: 0, open: false } })
    if (stopping) { await vite.close(); return { url, closed, close, restart } }
    await vite.listen()
    const address = vite.httpServer.address()
    url = `http://127.0.0.1:${address.port}/`
    console.log(`[dev] Vite 已就绪：${url}`)
    emit({ type: 'vite-ready', url })
    watchers.push(await watchSources({ root, onChanges: batch => {
      for (const change of batch) { changes.set(change.path, change); diagnostics.write('watched_file_changed', change) }
      for (const change of batch) console.log(`[dev] 文件内容${change.type === 'deleted' ? '删除' : change.type === 'added' ? '新增' : '变化'}：${change.path}`)
      scheduleRestart()
    }, onError: error => { console.error(`[dev] 文件监听失败：${error.message}`); void close(1) } }))
    if (stopping) { for (const watcher of watchers) watcher.close(); return { url, closed, close, restart } }
    launchDesktop()
    return { url, closed, close, restart }
  } catch (error) { diagnostics.write('supervisor_start_failed', { error }); console.error(`[dev] 开发启动失败：${error.message}`); await close(1); throw error }
}
