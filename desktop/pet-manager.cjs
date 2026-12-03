/** Own the independently installed dsh-pet runtime and its local state bridge. */
const fs = require('node:fs/promises')
const path = require('node:path')
const { spawn, execFile } = require('node:child_process')
const { promisify } = require('node:util')
const { randomUUID } = require('node:crypto')
const { setTimeout: delay } = require('node:timers/promises')
const { hidePetNameTooltip } = require('./pet-tooltip.cjs')

const runFile = promisify(execFile)
const initialVersion = '0.4.7'
const registry = 'https://registry.npmjs.org'
const versionPattern = /^\d+\.\d+\.\d+$/
const states = new Set(['idle', 'thinking', 'working', 'success', 'error'])

/** @param {{directory:string, runtimeDir:string|null, electronPath?:string, bundledPackage?:string, activity:()=>Promise<string>}} options */
function createPetManager({ directory, runtimeDir, electronPath, bundledPackage, activity }) {
  const preferences = path.join(directory, 'preferences.json')
  const home = path.join(directory, 'profile')
  const runtimeFile = path.join(home, 'dsh-pet', 'standalone-runtime.json')
  let config = { autoStart: false, sync: true, slot: '', version: '' }
  let instance, timer, pending, operation, signal, availableVersion = '', updateChecked = false, error = '', closed = false
  const initialized = fs.readFile(preferences, 'utf8').then(text => {
    const saved = JSON.parse(text)
    config.autoStart = saved.autoStart === true
    config.sync = saved.sync !== false
    if (versionPattern.test(saved.version) && /^[a-f0-9-]{36}$/.test(saved.slot)) {
      config.slot = saved.slot
      config.version = saved.version
    }
  }).catch(reason => { if (reason.code !== 'ENOENT') error = '桌宠设置读取失败' })

  /** Commit settings and the selected package together. */
  async function save(next) {
    await fs.mkdir(directory, { recursive: true })
    const temporary = path.join(directory, `${randomUUID()}.json`)
    await fs.writeFile(temporary, JSON.stringify(next))
    await fs.rename(temporary, preferences)
    config = next
  }

  /** Return UI state without exposing local credentials or filesystem paths. */
  async function status() {
    await initialized
    return { autoStart: config.autoStart, sync: config.sync, version: config.version, availableVersion, updateChecked,
      running: Boolean(instance?.ready), busy: Boolean(pending), activity: instance?.lastState || 'idle', error }
  }

  /** Resolve the bundled runtime, or the developer's npm environment. */
  async function nodeRuntime() {
    if (runtimeDir) return { node: path.join(runtimeDir, 'node.exe'), npm: path.join(runtimeDir, 'npm', 'bin', 'npm-cli.js') }
    const node = process.env.npm_node_execpath || (await runFile('where.exe', ['node.exe'], { windowsHide: true })).stdout.trim().split(/\r?\n/)[0]
    return { node, npm: process.env.npm_execpath || path.join(path.dirname(node), 'node_modules', 'npm', 'bin', 'npm-cli.js') }
  }

  /** Start only fixed executables with a minimal environment. */
  function childEnvironment() {
    const env = { DSH_HOME: home }
    const inherited = new Set(['PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP'])
    for (const [key, value] of Object.entries(process.env)) if (inherited.has(key.toUpperCase())) env[key] = value
    if (electronPath) env.DSH_PET_ELECTRON_PATH = electronPath
    return env
  }

  /** Call the authenticated loopback API of the owned process. */
  async function request(pet, route, method = 'GET', body) {
    const response = await fetch(pet.endpoint + route, {
      method, redirect: 'error', signal: AbortSignal.timeout(2000),
      headers: { 'x-dsh-pet-token': pet.token, 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    if (!response.ok) throw new Error('桌宠接口暂不可用')
    if (response.status === 204) return
    const value = await response.json()
    if (value?.ok === false) throw new Error('桌宠未接受状态更新')
    return value
  }

  /** Update at most once per state change and retry after transient failures. */
  async function synchronize(pet) {
    if (pet.syncing || instance !== pet || Date.now() < (pet.noticeUntil ?? 0)) return
    pet.syncing = true
    try {
      const state = config.sync ? await activity() : 'idle'
      if (instance !== pet || Date.now() < (pet.noticeUntil ?? 0) || !states.has(state) || state === pet.lastState) return
      if (state === 'idle') await request(pet, '/dsh-pet-7340/work-status', 'DELETE')
      else await request(pet, '/dsh-pet-7340/work-status', 'POST', { state, task: null })
      pet.lastState = state
    } catch { /* A desktop pet outage must never interrupt a task. */ }
    finally { pet.syncing = false }
  }

  /** Stop the owned process gracefully and bound the shutdown time. */
  async function stop() {
    clearInterval(timer)
    const pet = instance
    instance = undefined
    if (!pet) return
    if (pet.endpoint) await request(pet, '/shutdown', 'POST').catch(() => {})
    await Promise.race([pet.exited, delay(3000, undefined, { ref: false })])
    if (!pet.ended) {
      if (pet.child.pid) await runFile('taskkill.exe', ['/PID', String(pet.child.pid), '/T', '/F'], { windowsHide: true }).catch(() => pet.child.kill())
      await Promise.race([pet.exited, delay(1500, undefined, { ref: false })])
      if (!pet.ended) {
        instance = pet
        throw new Error('桌宠进程尚未退出')
      }
    }
  }

  /** Launch a package and verify its private port, state API and desktop helper. */
  async function start(slot = config.slot) {
    if (instance?.endpoint) return
    if (!slot) throw new Error('请先安装桌宠')
    const { node } = await nodeRuntime()
    const folder = path.join(directory, 'versions', slot, 'node_modules', 'dsh-pet')
    const entry = path.join(folder, 'lib', 'standalone.js')
    await fs.access(entry)
    signal?.throwIfAborted()
    await hidePetNameTooltip(folder)
    signal?.throwIfAborted()
    const child = spawn(node, [entry], { cwd: folder, env: childEnvironment(), windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] })
    const pet = { child, endpoint: '', token: '', lastState: '', desktopReady: false, ready: false, ended: false, syncing: false }
    instance = pet
    let tail = ''
    child.stdout.on('data', data => {
      tail = (tail + data.toString()).slice(-8192)
      if (tail.includes('desktop helper started')) pet.desktopReady = true
    })
    child.stderr.resume()
    pet.exited = new Promise(resolve => {
      const finish = () => {
        pet.ended = true
        if (instance === pet && pet.endpoint) {
          instance = undefined
          clearInterval(timer)
          error = '桌宠进程已退出，可以重新启动'
        }
        resolve()
      }
      child.once('exit', finish)
      child.once('error', finish)
    })
    try {
      const deadline = Date.now() + 180000
      while (!pet.ended && Date.now() < deadline) {
        signal?.throwIfAborted()
        let info
        try { info = JSON.parse(await fs.readFile(runtimeFile, 'utf8')) } catch { /* Upstream is still starting. */ }
        if (info?.pid === child.pid && Number.isInteger(info.port) && info.port > 0 && info.port < 65536 && typeof info.token === 'string') {
          pet.endpoint = `http://127.0.0.1:${info.port}`
          pet.token = info.token
          if (pet.desktopReady) {
            await request(pet, '/dsh-pet-7340/work-status', 'POST', { state: 'thinking', task: null })
            await request(pet, '/dsh-pet-7340/work-status', 'DELETE')
            pet.lastState = 'idle'
            pet.ready = true
            timer = setInterval(() => void synchronize(pet), 750)
            void synchronize(pet)
            return
          }
        }
        await delay(200, undefined, { signal })
      }
      throw new Error('桌宠窗口启动失败或超时，请检查网络后重试')
    } catch (reason) { await stop(); throw reason }
  }

  /** Install an exact npm version in a new directory, then switch only after probing. */
  async function install(version) {
    const { node, npm } = await nodeRuntime()
    const slot = randomUUID()
    const target = path.join(directory, 'versions', slot)
    await fs.mkdir(target, { recursive: true })
    const before = config
    const wasRunning = Boolean(instance?.endpoint)
    let switched = false
    try {
      if (bundledPackage && version === initialVersion) {
        await fs.cp(bundledPackage, path.join(target, 'node_modules'), { recursive: true })
      } else await runFile(node, [npm, 'install', `dsh-pet@${version}`, '--prefix', target, '--save-exact', '--omit=dev',
        '--ignore-scripts', '--legacy-peer-deps', '--no-fund', '--no-audit', `--registry=${registry}`,
        '--cache', path.join(directory, 'npm-cache'), '--prefer-offline', '--fetch-retries=1', '--fetch-timeout=240000'], {
        cwd: target, env: childEnvironment(), windowsHide: true, timeout: 600000, signal,
      }).catch(() => { throw new Error('桌宠下载安装失败，请检查网络后重试') })
      signal?.throwIfAborted()
      await stop()
      switched = true
      await start(slot)
      if (before.slot && !wasRunning) await stop()
      await save({ ...before, slot, version })
      if (availableVersion === version) availableVersion = ''
      if (before.slot) await fs.rm(path.join(directory, 'versions', before.slot), { recursive: true, force: true }).catch(() => {})
    } catch (reason) {
      if (switched) {
        await stop()
        if (wasRunning && !closed) await start(before.slot).catch(() => {})
      }
      await fs.rm(target, { recursive: true, force: true }).catch(() => {})
      throw reason
    }
  }

  /** Serialize state mutations and keep transient failures visible in Settings. */
  async function act(action, value) {
    await initialized
    if (closed || pending) throw new Error('桌宠正在处理另一项操作')
    error = ''
    operation = new AbortController()
    signal = operation.signal
    pending = (async () => {
      switch (action) {
        case 'install': if (!config.version) await install(initialVersion); break
        case 'start': await start(); break
        case 'stop': await stop(); break
        case 'check': {
          const response = await fetch(`${registry}/dsh-pet/latest`, { signal: AbortSignal.any([signal, AbortSignal.timeout(10000)]) })
          if (!response.ok) throw new Error('无法检查桌宠更新')
          const { version } = await response.json()
          if (!versionPattern.test(version)) throw new Error('更新版本无效')
          const current = (config.version || initialVersion).split('.').map(Number)
          const compared = version.split('.').map(Number).map((part, index) => part - current[index]).find(part => part !== 0)
          availableVersion = compared > 0 ? version : ''
          updateChecked = true
          break
        }
        case 'update': if (config.version && availableVersion) await install(availableVersion); break
        case 'configure': {
          if (typeof value?.autoStart !== 'boolean' || typeof value?.sync !== 'boolean') throw new Error('桌宠设置无效')
          await save({ ...config, autoStart: value.autoStart, sync: value.sync })
          if (instance?.endpoint) void synchronize(instance)
          break
        }
        default: throw new Error('未知桌宠操作')
      }
    })()
    try { await pending } catch (reason) {
      error = reason.code ? '桌宠操作失败，请检查本机运行时和数据目录' : reason.message
    }
    finally { pending = undefined; signal = undefined; operation = undefined }
    return status()
  }

  /** Honor auto-start only after the application's own services are ready. */
  async function boot() { await initialized; if (config.autoStart && config.slot && !closed) await act('start') }

  /** Acknowledge terminal states only when the active pet accepts the animation. */
  async function notifyTask(status) {
    const pet = instance
    if (!config.sync || !pet?.ready || pet.ended || !['completed', 'failed'].includes(status)) return false
    const state = status === 'completed' ? 'success' : 'error'
    pet.noticeUntil = Date.now() + 7000
    try {
      await request(pet, '/dsh-pet-7340/work-status', 'POST', { state, task: null })
      if (instance !== pet || pet.ended) return false
      pet.lastState = state
      return true
    } catch { pet.noticeUntil = 0; return false }
  }

  /** Abort an in-progress installation or launch before closing the owned pet. */
  async function close() {
    closed = true
    operation?.abort()
    await pending?.catch(() => {})
    await stop()
  }

  return { status, act, boot, close, notifyTask }
}

module.exports = { createPetManager }
