const { app, BrowserWindow, Menu, ipcMain, shell, Notification, net, protocol } = require('electron')
const fs = require('node:fs/promises')
const { mkdirSync } = require('node:fs')
const path = require('node:path')
const { pathToFileURL } = require('node:url')
const { setTimeout: delay } = require('node:timers/promises')
const { createPetManager } = require('../pet-manager.cjs')
const { createTaskNotifier } = require('../task-notifier.cjs')
const { registerWindowControls } = require('../window-controls.cjs')
const { openDocument } = require('../open-document.cjs')
const { scheme, localUrl, isLocalWorkspace, probeGateway, createWorkspaceHandler } = require('./local-workspace.cjs')

protocol.registerSchemesAsPrivileged([{ scheme, privileges: { standard: true, secure: true, supportFetchAPI: true, stream: true, codeCache: true } }])
app.setName('渡鸦远程桌面')
app.setAppUserModelId('local.raven.watcher.remote')
const customUserData = app.commandLine.getSwitchValue('user-data-dir')
const dataDirectory = customUserData ? path.resolve(customUserData) : path.join(app.getPath('appData'), 'Raven-Watcher-Remote')
mkdirSync(dataDirectory, { recursive: true })
app.setPath('userData', dataDirectory)
const setupFile = path.join(__dirname, 'setup.html')
const setupUrl = pathToFileURL(setupFile).href
const configFile = path.join(app.getPath('userData'), 'server.json')
let window, pets, origin = '', connecting = false, closing = false
/** @type {'local' | 'web'} */
let mode = 'local'
let localConnection
let connectionError = ''
let controls
let quitting = false
let noticeMonitor
const desktopHeaders = { 'X-Raven-Client': 'remote-desktop' }
const notifyTask = createTaskNotifier({
  Notification, title: '渡鸦远程桌面', getPet: () => pets, available: () => !quitting,
  onError: error => console.error('任务通知失败', error.name),
})

/** Accept a bare domain or a root HTTPS address. */
function serverOrigin(value) {
  if (typeof value !== 'string' || !value.trim() || value.length > 2048) throw new Error('请输入 HTTPS 服务地址')
  const address = value.trim()
  let url
  try { url = new URL(address.includes('://') ? address : 'https://' + address) }
  catch { throw new Error('服务地址格式无效') }
  if (url.protocol !== 'https:' || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw new Error('请输入 HTTPS 服务根地址')
  }
  return url.origin
}

/** Reuse one compatibility check across concurrent API requests. @param {string} target */
function selectLocalConnection(target) {
  let check
  localConnection = {
    origin: target,
    ensureCompatible() {
      return check ??= probeGateway(target, 'local').catch(error => { check = undefined; throw error })
    },
  }
}

/** Match the selected workspace or its local system page by protocol and host. @param {string} value */
function isWorkspace(value) {
  if (!origin || !value) return false
  const url = new URL(value)
  return mode === 'local' ? isLocalWorkspace(url) : url.protocol === 'https:' && url.origin === origin
}

/** Restrict access to the matching top-level local or server page. */
function authorize(event, setup) {
  const frame = event.senderFrame
  if (event.sender !== window?.webContents || !frame || frame !== event.sender.mainFrame ||
      (setup ? frame.url !== setupUrl : !isWorkspace(frame.url))) {
    throw new Error('此页面无法使用该操作')
  }
}

/** Switch explicitly or recheck an open local workspace without reloading its draft. */
async function connect(target, selectedMode, remember) {
  if (connecting) throw new Error('正在连接，请稍候')
  connecting = true
  connectionError = ''
  const previous = origin
  const previousMode = mode
  const wasWorkspace = isWorkspace(window.webContents.getURL())
  try {
    if (selectedMode === 'local') {
      selectLocalConnection(target)
      await localConnection.ensureCompatible()
    } else await probeGateway(target, selectedMode)
    origin = target
    mode = selectedMode
    const reuseWindow = !remember && selectedMode === 'local' && wasWorkspace
    if (!reuseWindow) await window.loadURL(selectedMode === 'local' ? localUrl : target)
    if (remember) {
      await fs.mkdir(path.dirname(configFile), { recursive: true })
      await fs.writeFile(configFile + '.tmp', JSON.stringify({ origin, mode }))
      await fs.rename(configFile + '.tmp', configFile)
    }
    return reuseWindow
  } catch (error) {
    connectionError = error.message
    origin = previous
    mode = previousMode
    if (previous && previousMode === 'local') selectLocalConnection(previous)
    if (!(wasWorkspace && previousMode === 'local') && window.webContents.getURL() !== setupUrl) await window.loadFile(setupFile)
    throw new Error(connectionError)
  } finally { connecting = false }
}

/** Poll only the current account through the window's cookie session. */
async function petActivity() {
  if (!window || window.isDestroyed() || !isWorkspace(window.webContents.getURL())) return 'idle'
  const response = await window.webContents.session.fetch(origin + '/remote/pet-activity', {
    credentials: 'include', headers: desktopHeaders, redirect: 'error', signal: AbortSignal.timeout(2500),
  })
  if (!response.ok) return 'idle'
  return (await response.json()).state
}

/** Follow this window's authenticated session even when the chat observer detaches. */
function monitorTaskNotices(web) {
  noticeMonitor?.abort()
  if (!isWorkspace(web.getURL())) return
  const controller = new AbortController()
  noticeMonitor = controller
  const { signal } = controller
  const target = origin
  const endpoint = target + '/remote/task-notices'
  const request = (query, timeout) => web.session.fetch(endpoint + query, {
    credentials: 'include', headers: desktopHeaders, redirect: 'error',
    signal: AbortSignal.any([signal, AbortSignal.timeout(timeout)]),
  })

  /** Open a chat only while its original remote session is still active. */
  async function openConversation(recipient, conversation) {
    if (window?.isDestroyed() || origin !== target || !isWorkspace(web.getURL()) || signal.aborted) return
    controls?.show()
    const response = await request('?wait=0', 5000)
    if (response.ok && (await response.json()).recipient === recipient && !signal.aborted) {
      web.send('task-notice:open', conversation)
    }
  }

  /** Continue after a tunnel interruption, using the last seen event as a cursor. */
  async function receive() {
    let cursor = '', session = ''
    while (!signal.aborted) {
      try {
        const response = await request(cursor ? '?after=' + encodeURIComponent(cursor) : '', 22000)
        if (response.ok) {
          const { events, recipient } = await response.json()
          if (signal.aborted) return
          if (session !== recipient) cursor = ''
          session = recipient
          for (const event of events) {
            cursor = event.cursor
            void notifyTask(`${target}:${recipient}`, event, conversation => openConversation(recipient, conversation))
          }
          continue
        }
        if (response.status === 401) { cursor = ''; session = '' }
      } catch { /* The next request resumes delivery after a tunnel or session interruption. */ }
      await delay(6000, undefined, { signal, ref: false }).catch(() => {})
    }
  }
  void receive()
}

async function start() {
  const icon = path.join(__dirname, '../assets/raven.ico')
  window = new BrowserWindow({
    title: '渡鸦远程桌面', frame: false, icon, width: 1240, height: 820, minWidth: 760, minHeight: 530,
    show: !app.commandLine.hasSwitch('test-hidden'),
    webPreferences: { preload: path.join(__dirname, 'preload.cjs'), partition: 'persist:raven-remote', nodeIntegration: false, contextIsolation: true, sandbox: true },
  })
  const web = window.webContents
  web.session.protocol.handle(scheme, createWorkspaceHandler({
    root: path.join(__dirname, '../../frontend/dist'),
    fileFetch: (url, options) => net.fetch(url, options),
    sessionFetch: (url, options) => web.session.fetch(url, options),
    connection: () => mode === 'local' ? localConnection : undefined,
  }))
  web.on('did-finish-load', () => monitorTaskNotices(web))
  controls = registerWindowControls(() => window, event => authorize(event, event.senderFrame?.url === setupUrl), () => app.quit(),
    undefined, () => quitting || connecting)
  controls.attach()
  window.on('close', event => {
    if (quitting) return
    event.preventDefault()
    window.setSkipTaskbar(true)
    window.hide()
  })
  web.session.setPermissionRequestHandler((_contents, _permission, callback) => callback(false))
  web.session.setPermissionCheckHandler(() => false)
  for (const name of ['will-frame-navigate', 'will-redirect']) {
    web.on(name, event => {
      if (event.url !== setupUrl && !isWorkspace(event.url)) event.preventDefault()
    })
  }
  web.setWindowOpenHandler(({ url }) => {
    const target = new URL(url)
    if (isLocalWorkspace(target) && target.pathname === '/download' && origin) target.href = origin + '/download'
    if (['http:', 'https:'].includes(target.protocol)) void shell.openExternal(target.href).catch(() => {})
    return { action: 'deny' }
  })
  web.on('did-fail-load', (_event, code, _message, url, main) => {
    if (main && code !== -3 && !connecting && url !== setupUrl) void window.loadFile(setupFile)
  })
  Menu.setApplicationMenu(null)
  ipcMain.handle('remote-client:service', async (event, action) => {
    authorize(event, false)
    if (action === 'address' && !connecting) await window.loadFile(setupFile)
    else if (action === 'reconnect') return connect(origin, mode, false)
    else throw new Error('服务操作不可用')
  })
  ipcMain.handle('document:open-original', (event, selection) => {
    authorize(event, false)
    const target = origin
    return openDocument(selection, {
      fetchOriginal: route => web.session.fetch(target + '/api' + route, {
        credentials: 'include', redirect: 'error', signal: AbortSignal.timeout(60000),
      }),
      root: path.join(dataDirectory, 'opened-documents'),
      openPath: file => shell.openPath(file),
    })
  })
  pets = createPetManager({
    directory: path.join(app.getPath('userData'), 'pet'),
    runtimeDir: app.isPackaged ? path.join(process.resourcesPath, 'pet-node') : null,
    bundledPackage: app.isPackaged ? path.join(process.resourcesPath, 'pet-package', 'node_modules') : undefined,
    electronPath: app.isPackaged ? path.join(process.resourcesPath, 'pet-electron', 'electron.exe') : process.execPath,
    activity: petActivity,
  })
  ipcMain.handle('remote-client:address', event => { authorize(event, true); return { origin, mode, error: connectionError } })
  ipcMain.handle('remote-client:connect', async (event, address, selectedMode) => {
    authorize(event, true)
    if (selectedMode !== 'local' && selectedMode !== 'web') throw new Error('请选择界面模式')
    await connect(serverOrigin(address), selectedMode, true)
  })
  ipcMain.handle('remote-client:pet-status', async event => { authorize(event, false); return { ...await pets.status(), canManage: true } })
  ipcMain.handle('remote-client:pet-act', async (event, action, value) => {
    authorize(event, false)
    return { ...await pets.act(action, value), canManage: true }
  })
  try {
    const saved = JSON.parse(await fs.readFile(configFile, 'utf8'))
    origin = serverOrigin(saved.origin)
    mode = saved.mode === 'web' ? 'web' : 'local'
    if (mode === 'local') {
      selectLocalConnection(origin)
      await window.loadURL(localUrl)
    } else await connect(origin, mode, false)
  } catch {
    if (web.getURL() !== setupUrl) await window.loadFile(setupFile)
  }
  void pets.boot().catch(() => {})
}

if (!app.requestSingleInstanceLock()) app.quit()
else {
  app.on('second-instance', () => controls?.show())
  app.on('window-all-closed', () => app.quit())
  app.on('before-quit', event => {
    quitting = true
    noticeMonitor?.abort()
    if (!pets || closing) return
    event.preventDefault()
    closing = true
    void pets.close().finally(() => app.quit())
  })
  app.on('will-quit', () => controls?.destroy())
  void app.whenReady().then(start).catch(error => { console.error(error); app.quit() })
}
