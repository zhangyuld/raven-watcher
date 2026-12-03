/** Desktop lifecycle, encrypted credentials and the owned Python backend. */
const { app, BrowserWindow, ipcMain, dialog, safeStorage, shell, clipboard, Notification } = require('electron')
if (app.commandLine.hasSwitch('credential-recovery-worker')) {
  require('./credential-recovery-worker.cjs').run()
} else {
const { spawn } = require('node:child_process')
const { randomBytes } = require('node:crypto')
const { mkdirSync } = require('node:fs')
const path = require('node:path')
const readline = require('node:readline')
const { registerWindowControls } = require('./window-controls.cjs')
const { createPetManager } = require('./pet-manager.cjs')
const { createTaskNotifier } = require('./task-notifier.cjs')
const { loadWorkspace, isWorkspaceUrl } = require('./window-loader.cjs')
const { prepareEncryptionContext, restoreCredentials } = require('./credential-vault.cjs')
const { importBundledData } = require('./bundled-data.cjs')
const { siteBackup, previewSiteBackup, workspace: backupWorkspace } = require('./site-backup.cjs')
const { developmentUrl, connectDevelopmentOwner } = require('./development.cjs')
const { AsyncLocalStorage } = require('node:async_hooks')
const { createAccounts } = require('./accounts.cjs')
const { createAccountHosts } = require('./account-hosts.cjs')
const { createRemoteGateway } = require('./remote-gateway.cjs')
const { createClientDownloads } = require('./client-downloads.cjs')
const { mainDataDirectory } = require('./data-paths.cjs')
const { stageRuntimeSources } = require('./runtime-sources.cjs')
const { openDocument } = require('./open-document.cjs')
const devUrl = developmentUrl(app.isPackaged, process.env.RAVEN_DEV_SERVER_URL)
const managedDevelopment = !!devUrl && process.env.RAVEN_DEV_MANAGED === '1'

let backend
let runtime
let developmentRuntime
let window
let quitting = false
let quitInProgress = false
let shuttingDown = false
let siteBackupBusy = false
let pendingSiteBackup, siteBackupExpiry
let shutdownReason = 'user_exit'
const root = path.join(__dirname, '..')
const customUserData = app.commandLine.getSwitchValue('user-data-dir')
// Only an explicitly supplied legacy source participates in the historical workbench import.
const explicitLegacy = app.commandLine.getSwitchValue('legacy-user-data-dir')
const legacyDirectories = explicitLegacy ? [path.resolve(explicitLegacy)] : customUserData ? [path.resolve(customUserData)] : []
app.setName('Raven-Watcher')
app.setAppUserModelId('local.raven.watcher')
const profileDirectory = customUserData ? path.resolve(customUserData) : mainDataDirectory(app.getPath('appData'))
mkdirSync(profileDirectory, { recursive: true })
app.setPath('userData', profileDirectory)
app.setPath('sessionData', profileDirectory)
const clientDownloads = createClientDownloads(app.getPath('userData'))
let pendingClientFile
const diagnostics = require('./diagnostics.cjs').createDiagnostics({ directory: app.getPath('userData'), component: 'desktop' })
diagnostics.write('desktop_starting', { version: app.getVersion(), managedDevelopment })
process.on('uncaughtExceptionMonitor', (error, origin) => diagnostics.write('uncaught_exception', { error, origin }))
process.on('warning', warning => diagnostics.write('process_warning', { name: warning.name, stack: String(warning.stack || '').split('\n').slice(1).join('\n') }))
process.on('exit', code => diagnostics.write('desktop_exit', { code, expected: quitting || quitInProgress }))
app.on('child-process-gone', (_event, details) => diagnostics.write('child_process_gone', details))
prepareEncryptionContext(app.getPath('userData'), legacyDirectories)
let credentialWarnings = {}
let windowControls
let remoteGateway
let pets
let accounts, accountHosts, activeHost
/** @type {{accountId: string, accountRevision: string} | null} */
let desktopIdentity = null
const notifyTask = createTaskNotifier({
  Notification, title: '渡鸦 Raven-Watcher', getPet: () => pets,
  available: () => !quitting && !shuttingDown,
  onError: error => diagnostics.write('task_notice_failed', { error }),
})

/** Route each backend event to its originating desktop. */
function showTaskNotice(accountId, value) {
  if (value.recipient !== 'host') {
    remoteGateway?.publishTaskNotice(value)
    return
  }
  void notifyTask(accountId, value, conversation => {
    windowControls?.show()
    if (desktopIdentity?.accountId === accountId && accounts?.valid(desktopIdentity) && window && !window.isDestroyed()) {
      window.webContents.send('task-notice:open', conversation)
    }
  })
}
let developmentDraining = false
const accountScope = new AsyncLocalStorage()
/** Capture an account context for the full lifetime of every asynchronous native operation. */
const currentRuntime = () => accountScope.getStore()?.runtime || runtime
const currentWarnings = () => accountScope.getStore()?.warnings || credentialWarnings
const testHidden = app.commandLine.hasSwitch('test-hidden')
/** Resolve persistent user storage independently of installation files. */
const dataDirectory = () => accountScope.getStore()?.directory || app.getPath('userData')
/** Resolve the one document allowed to invoke the preload bridge. */
const trustedRenderers = new Set()
const rendererUrl = () => devUrl || (activeHost?.runtime || runtime).baseUrl + '/'

/** Call a fixed local API route. @param {string} route @param {unknown} [body] @param {string} [method] @param {number} [timeout] */
async function backendRequest(route, body, method = body === undefined ? 'GET' : 'PUT', timeout = 5000) {
  const target = currentRuntime()
  const response = await fetch(target.baseUrl + route, {
    method,
    headers: { Authorization: `Bearer ${target.token}`, 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(timeout),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => ({}))
    throw new Error(typeof error.detail === 'string' ? error.detail : '连接参数无效或内部服务请求失败')
  }
  return response.json()
}

/** Wait until the bound HTTP socket has completed application startup. */
async function waitForHealth() {
  const deadline = Date.now() + 20000
  while (Date.now() < deadline && backend?.exitCode === null) {
    try { await backendRequest('/health'); return } catch { /* Startup may still be in progress. */ }
    await new Promise(resolve => setTimeout(resolve, 150))
  }
  throw new Error('Python 后端未能就绪，请检查安装是否完整')
}

/** Start a bundled executable in production and the project virtualenv in development. */
async function startBackend() {
  const resources = app.isPackaged ? process.resourcesPath : root
  if (!app.isPackaged && !developmentRuntime) developmentRuntime = await stageRuntimeSources(root, app.getPath('temp'))
  const python = app.isPackaged
    ? path.join(resources, 'python', process.platform === 'win32' ? 'python.exe' : 'bin/python3')
    : path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
  const executable = app.isPackaged
    ? path.join(resources, 'backend', process.platform === 'win32' ? 'agent-backend.exe' : 'agent-backend')
    : python
  const token = randomBytes(32).toString('hex')
  const argumentsList = [
    ...(!app.isPackaged ? ['-m', 'app.main'] : []),
    '--data-dir', dataDirectory(), '--resources', resources, '--tool-python', python,
    ...(developmentRuntime ? ['--runtime-sources', developmentRuntime.root] : []),
    ...(!app.isPackaged ? ['--development'] : []),
    ...(devUrl ? ['--dev-origin', new URL(devUrl).origin] : []),
    ...legacyDirectories.flatMap(directory => ['--legacy-data-dir', directory]),
  ]
  backend = spawn(executable, argumentsList, {
    cwd: app.isPackaged ? resources : path.join(root, 'backend'),
    env: { ...process.env, AGENT_SESSION_TOKEN: token, RAVEN_ACCOUNT_REGISTRY: path.join(app.getPath('userData'), 'accounts.json'), RAVEN_ACCOUNT_ID: 'legacy', RAVEN_DIAGNOSTIC_ROOT: app.getPath('userData'), RAVEN_DESKTOP_EVENTS: '1', PYTHONUTF8: '1', PYTHONUNBUFFERED: '1' },
    windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'],
  })
  // Do not log payloads or provider credentials from the managed process.
  diagnostics.attach(backend, { role: 'primary' })
  backend.on('exit', (code, signal) => diagnostics.write(shuttingDown ? 'backend_expected_exit' : 'backend_unexpected_exit', { backendPid: backend.pid, code, signal }))
  backend.stdin.on('error', () => {})
  const port = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('Python 后端启动超时')), 30000)
    const lines = readline.createInterface({ input: backend.stdout })
    const fail = () => { clearTimeout(timer); reject(new Error('Python 后端启动失败，请检查安装文件')) }
    backend.once('error', fail)
    backend.once('exit', fail)
    lines.on('line', line => {
      try {
        const value = JSON.parse(line)
        if (value.event === 'task-notice') void showTaskNotice('legacy', value)
        if (value.event === 'bound' && Number.isInteger(value.port)) {
          clearTimeout(timer)
          resolve(value.port)
        }
      } catch { /* Ignore non-protocol output. */ }
    })
  })
  runtime = { baseUrl: `http://127.0.0.1:${port}`, token, version: app.getVersion() }
  await waitForHealth()
  credentialWarnings = await restoreCredentials({ directory: dataDirectory(), sources: legacyDirectories, request: backendRequest, save: saveConnection })
  backend.once('exit', () => {
    if (!shuttingDown) {
      shutdownReason = 'backend_unexpected_exit'
      dialog.showErrorBox('渡鸦 Raven-Watcher', '内部服务意外退出。请重新打开应用，已保存的会话会保留。')
      app.quit()
    }
  })
}

/** Validate a transient key without logging or persisting it. @param {unknown} key @returns {string | undefined} */
function validatedKey(key) {
  if (key === undefined || key === '') return undefined
  if (typeof key !== 'string' || !key.trim() || key.length > 4096) throw new Error('密钥不能为空或过长')
  return key.trim()
}

/** Save a profile and OS-encrypted key in a single backend transaction. @param {{connection: {id: string}, apiKey?: string}} value */
async function saveConnection(value) {
  const key = validatedKey(value.apiKey)
  let encrypted
  if (key !== undefined) {
    if (!await safeStorage.isAsyncEncryptionAvailable() || (process.platform === 'linux' && safeStorage.getSelectedStorageBackend() === 'basic_text')) throw new Error('系统安全存储不可用，无法保存密钥')
    encrypted = (await safeStorage.encryptStringAsync(key)).toString('base64')
  }
  const settings = await backendRequest(`/connections/${encodeURIComponent(value.connection.id)}`, { connection: value.connection, api_key: key, encrypted_api_key: encrypted })
  if (key !== undefined) delete currentWarnings()[value.connection.id]
  return settings
}

/** Start the optional browser entry after the credential vault is ready. */
async function startRemoteAccess() {
  const commands = () => ({
    saveConnection,
    testConnection: value => backendRequest('/connections/test', { connection: value.connection, api_key: validatedKey(value.apiKey) }, 'POST', 605000),
    listModels: value => backendRequest('/connections/models', { connection: value.connection, api_key: validatedKey(value.apiKey) }, 'POST', 605000),
    credentialStatus: async value => { const status = await backendRequest(`/session/credentials/${encodeURIComponent(value.connectionId)}/status`); return { has_key: status.has_key, warning: currentWarnings()[value.connectionId] || '' } },
    saveWebSettings,
    testWebSettings: value => backendRequest('/web/test', { settings: value.settings }, 'POST', 300000),
  })
  const resolveAccount = async id => {
    const host = await accountHosts.get(id)
    const bound = Object.fromEntries(Object.entries(commands()).map(([key, action]) => [key, value => accountScope.run(host, () => action(value))]))
    return { runtime: () => host.runtime, request: (...args) => accountScope.run(host, () => backendRequest(...args)), commands: bound }
  }
  remoteGateway = createRemoteGateway({ directory: app.getPath('userData'), frontend: path.join(app.isPackaged ? process.resourcesPath : root, 'frontend/dist'), request: backendRequest, runtime: () => runtime, commands: commands(), accounts, resolveAccount, downloads: clientDownloads })
  await remoteGateway.start()
}

/** Reject IPC requests from any page other than this application's top frame. */
function authorizeFrame(event) {
  if (!window || event.sender !== window.webContents || event.senderFrame !== window.webContents.mainFrame || ![rendererUrl(), ...trustedRenderers].some(url => isWorkspaceUrl(event.senderFrame.url, url))) {
    throw new Error('页面无权访问桌面能力')
  }
}

/** Reject business IPC before login; account revisions revoke old authenticated windows. */
function authorizeSender(event) {
  authorizeFrame(event)
  if (!accounts.valid(desktopIdentity)) throw new Error('请先登录账户')
}

/** Persist keyless search preferences independently from model credentials. @param {{settings: object}} value */
async function saveWebSettings(value) {
  return backendRequest('/web/settings', { settings: value.settings })
}

/** Preserve the pre-account database and business files before assigning their owner. */
async function backupLegacyAccount() {
  const fs = require('node:fs/promises'), directory = app.getPath('userData')
  const target = path.join(directory, 'account-backups', randomBytes(16).toString('hex'))
  await fs.mkdir(target, { recursive: true })
  const python = app.isPackaged ? path.join(process.resourcesPath, 'python', 'python.exe') : path.join(root, '.venv', 'Scripts/python.exe')
  await new Promise((resolve, reject) => {
    const child = spawn(python, ['-c', 'import sqlite3,sys; a=sqlite3.connect(sys.argv[1]); b=sqlite3.connect(sys.argv[2]); a.backup(b); assert b.execute("PRAGMA integrity_check").fetchone()[0]=="ok"; b.close(); a.close()', path.join(directory, 'raven-watcher.sqlite3'), path.join(target, 'raven-watcher.sqlite3')], { windowsHide: true, stdio: 'ignore' })
    child.once('error', reject); child.once('exit', code => code === 0 ? resolve() : reject(new Error('旧数据库备份失败，尚未认领数据')))
  })
  for (const name of ['attachments', 'knowledge', 'memory', 'tools', 'skills', 'workspaces']) {
    const source = path.join(directory, name)
    try { await fs.cp(source, path.join(target, name), { recursive: true, errorOnExist: true }) } catch (error) { if (error.code !== 'ENOENT') throw error }
  }
}
/** Set up the account registry and isolated service pool before showing the login screen. */
async function initializeAccounts() {
  const directory = app.getPath('userData'), resources = app.isPackaged ? process.resourcesPath : root
  accounts = createAccounts({ directory, backup: backupLegacyAccount }); await accounts.start()
  accountHosts = createAccountHosts({ diagnostics, taskNotice: (id, value) => void showTaskNotice(id, value), canStart: () => !developmentDraining, resources, runtimeSources: developmentRuntime?.root, packaged: app.isPackaged, version: app.getVersion(), directory: id => accounts.workspace(id), registry: path.join(directory, 'accounts.json'), origin: () => new URL(rendererUrl()).origin,
    python: app.isPackaged ? path.join(resources, 'python', 'python.exe') : path.join(root, '.venv', 'Scripts/python.exe'),
    restore: host => accountScope.run(host, async () => { host.warnings = await restoreCredentials({ directory: host.directory, sources: [], request: backendRequest, save: saveConnection }) }),
  })
  accountHosts.seed('legacy', { directory, runtime, warnings: credentialWarnings })
  desktopIdentity = null; activeHost = null
}
/** Report the identity held by this Electron process and clear revoked accounts. */
function desktopAuthState() {
  if (!accounts.valid(desktopIdentity)) { desktopIdentity = null; activeHost = null }
  trustedRenderers.add(rendererUrl())
  return { setup: !accounts.ready(), defaultUsername: 'ravenAdmin', account: desktopIdentity ? accounts.public(desktopIdentity.accountId) : null, workspaceUrl: rendererUrl() }
}
/** Native-only account enrollment cannot be invoked by the public browser gateway. */
function registerAccountsBridge(register) {
  register('account:state', event => { authorizeFrame(event); return desktopAuthState() })
  register('account:login', async (event, value) => {
    authorizeFrame(event)
    if (!accounts.ready()) {
      if (value.username !== 'ravenAdmin') throw new Error('首次账户必须为ravenAdmin')
      await accounts.create(value)
    }
    const a = accounts.authenticate(value.username, value.password)
    if (!a) throw new Error('用户名或密码错误')
    const identity = { accountId: a.id, accountRevision: a.revision }
    const host = await accountHosts.get(a.id)
    if (!accounts.valid(identity)) throw new Error('账户已变更，请重新登录')
    desktopIdentity = identity; activeHost = host
    trustedRenderers.add(rendererUrl())
    return { account: accounts.public(a.id), workspaceUrl: rendererUrl() }
  })
  register('account:logout', event => {
    authorizeFrame(event)
    desktopIdentity = null; activeHost = null
    return rendererUrl()
  })
  register('account:list', event => { authorizeSender(event); if (!accounts.find(desktopIdentity.accountId).admin) throw new Error('仅管理员可管理账户'); return accounts.list() })
  register('account:create', (event, value) => { authorizeSender(event); if (!accounts.find(desktopIdentity.accountId).admin) throw new Error('仅管理员可创建账户'); return accounts.create(value) })
  register('account:update', (event, value) => { authorizeSender(event); return accounts.update(desktopIdentity.accountId, value) })
  register('account:moderation', (event, value) => { authorizeSender(event); return accounts.setModeration(desktopIdentity.accountId, value.id, value.enabled) })
  register('account:rename', (event, value) => { authorizeSender(event); return accounts.rename(desktopIdentity.accountId, value.id, value.name) })
  register('account:delete', (event, value) => {
    authorizeSender(event)
    const actor = accounts.find(desktopIdentity.accountId)
    if (!actor.admin || !/^[a-f0-9]{32}$/.test(value?.id ?? '') || actor.id === value.id) throw new Error('无权删除此账户')
    return accountHosts.withStopped(value.id, stop => accounts.remove(actor.id, value.id, value.eraseData, stop))
  })
}

/** Verify the trusted renderer and current administrator for every backup operation. */
function authorizeSiteBackup(event) {
  authorizeSender(event)
  if (!accounts.find(desktopIdentity.accountId)?.admin) throw new Error('仅管理员可管理整站备份')
}

/** Serialize desktop backup operations, including rollback directory maintenance. */
async function withSiteBackupLock(event, action) {
  authorizeSiteBackup(event)
  if (siteBackupBusy) throw new Error('已有备份操作正在进行')
  siteBackupBusy = true
  try { return await action() }
  finally { siteBackupBusy = false }
}

/** Release the decrypted preview on cancellation, consumption or timeout. */
function clearSiteBackupPreview() {
  clearTimeout(siteBackupExpiry)
  pendingSiteBackup = undefined
}

/** Bind the authenticated archive to the administrator and renderer that opened it. @param {import('electron').IpcMainInvokeEvent} event */
async function prepareSiteBackup(event) {
  clearSiteBackupPreview()
  const archive = await previewSiteBackup(window, () => authorizeSiteBackup(event))
  if (!archive) return null
  authorizeSiteBackup(event)
  const directory = app.getPath('userData')
  const targets = []
  for (const { id, username } of accounts.list()) {
    const workspace = await backupWorkspace(directory, id)
    const present = await require('node:fs/promises').lstat(path.join(workspace, 'raven-watcher.sqlite3')).catch(error => { if (error.code !== 'ENOENT') throw error })
    if (present?.isFile()) targets.push({ id, username })
  }
  const token = require('node:crypto').randomUUID()
  pendingSiteBackup = { archive, token, sender: event.sender, identity: desktopIdentity, targets }
  siteBackupExpiry = setTimeout(clearSiteBackupPreview, 5 * 60 * 1000)
  siteBackupExpiry.unref()
  return { token, version: archive.metadata.version, createdAt: archive.metadata.created_at, accounts: archive.accounts.map(({ id, username }) => ({ id, username, ready: archive.workspaces.has(id) })), targets }
}

/** Consume a preview once and validate the requested account mapping.
 * @param {import('electron').IpcMainInvokeEvent} event @param {import('../frontend/src/api/desktop/siteBackupTypes').SiteBackupSelection} selection
 */
async function restoreSiteBackup(event, selection) {
  const pending = pendingSiteBackup
  if (!pending || pending.token !== selection?.token || pending.identity !== desktopIdentity || pending.sender !== event.sender) throw new Error('备份预览已失效，请重新选择文件')
  clearSiteBackupPreview()
  if (selection.mode !== 'whole' && (selection.mode !== 'modules' || !pending.archive.workspaces.has(selection.source) || !pending.targets.some(account => account.id === selection.target) || !Array.isArray(selection.modules) || !selection.modules.length || selection.modules.length > 6 || selection.modules.some(value => !['settings', 'chat', 'knowledge', 'memory', 'tools', 'workspaces'].includes(value)) || new Set(selection.modules).size !== selection.modules.length)) throw new Error('请选择有效的来源账号、目标账号和恢复模块')
  if (selection.mode === 'modules') {
    if (selection.modules.includes('chat') !== selection.modules.includes('memory')) throw new Error('对话与记忆、认知图谱必须一并恢复')
    accounts.find(selection.target)
  }
  return runSiteBackup(event, pending.archive, selection)
}

/** Run a backup or restore while no account backend holds the business files open. */
async function runSiteBackup(event, archive, selection) {
  const directory = app.getPath('userData')
  let reload = false
  try {
    return await siteBackup({
      root: directory, resources: app.isPackaged ? process.resourcesPath : root,
      packaged: app.isPackaged, window, archive, selection, authorize: () => authorizeSiteBackup(event),
      offline: async (action, restoring = false) => {
        const identity = desktopIdentity
        const binding = accounts.binding()
        let restored = false
        const start = async () => {
          shuttingDown = false
          await startBackend()
          await initializeAccounts()
        }
        try {
          await stopBackend()
          const result = await action(async () => {
            try { await start() }
            finally { await stopBackend() }
          })
          restored = restoring
          return result
        } finally {
          await require('./data-package.cjs').recover(directory)
          await start()
          await startRemoteAccess()
          if (!restored && accounts.binding() === binding && accounts.valid(identity)) {
            const host = await accountHosts.get(identity.accountId)
            if (accounts.valid(identity)) { desktopIdentity = identity; activeHost = host }
          }
          reload = true
        }
      },
    })
  } catch (error) {
    if (reload) await dialog.showMessageBox(window, { type: 'error', message: '整站备份操作未完成', detail: error.message, buttons: ['确定'] })
    throw error
  } finally {
    if (reload) setTimeout(() => {
      trustedRenderers.add(rendererUrl())
      void loadWorkspace(window, rendererUrl()).catch(error => diagnostics.write('backup_reload_failed', { error }))
    }, 0)
  }
}

/** Register a fixed, narrow preload API rather than exposing Electron or filesystem access. */
function registerBridge() {
  const register = (channel, action) => ipcMain.handle(channel, (event, ...args) => {
    if (siteBackupBusy && !channel.startsWith('window:')) throw new Error('整站备份操作正在进行，请稍候')
    return accountScope.run(activeHost || {}, () => action(event, ...args))
  })
  registerAccountsBridge(register)
  ipcMain.handle('site-backup:export', event => accountScope.run({}, () => withSiteBackupLock(event, () => runSiteBackup(event))))
  ipcMain.handle('site-backup:preview', event => withSiteBackupLock(event, () => prepareSiteBackup(event)))
  ipcMain.handle('site-backup:import', (event, selection) => accountScope.run({}, () => withSiteBackupLock(event, () => restoreSiteBackup(event, selection))))
  register('site-backup:cancel', (event, token) => {
    authorizeSiteBackup(event)
    if (pendingSiteBackup?.token === token && pendingSiteBackup.sender === event.sender) clearSiteBackupPreview()
  })
  register('site-backup:open-rollback', event => withSiteBackupLock(event, async () => {
    const directory = app.getPath('userData')
    const [latest] = await require('./data-package.cjs').rollbackBackups(directory)
    if (latest) shell.showItemInFolder(latest.path)
    else {
      const error = await shell.openPath(directory)
      if (error) throw new Error(error)
    }
  }))
  register('site-backup:clean-rollback', event => withSiteBackupLock(event,
    () => require('./data-package.cjs').cleanRollbackBackups(app.getPath('userData'))))
  register('remote:status', event => { authorizeSender(event); if(!accounts.find(desktopIdentity.accountId).admin) throw new Error('仅管理员可管理远程入口'); return remoteGateway.status() })
  /** Check the signed-in native administrator before touching public release state. */
  const authorizeReleaseAdmin = event => {
    authorizeSender(event)
    if (!accounts.find(desktopIdentity.accountId).admin) throw new Error('仅本机管理员可发布安装包')
  }
  register('downloads:read', event => { authorizeReleaseAdmin(event); return clientDownloads.read() })
  register('downloads:choose', async event => {
    authorizeReleaseAdmin(event)
    const result = await dialog.showOpenDialog({ title: '选择普通安装包', properties: ['openFile'],
      filters: [{ name: '安装包', extensions: ['exe', 'apk'] }] })
    if (result.canceled || !result.filePaths[0]) return null
    authorizeReleaseAdmin(event)
    const source = result.filePaths[0]
    pendingClientFile = { token: randomBytes(24).toString('hex'), source, expires: Date.now() + 30 * 60 * 1000 }
    return { token: pendingClientFile.token, name: path.basename(source) }
  })
  register('downloads:save', async (event, value) => {
    authorizeReleaseAdmin(event)
    let selected
    if (value?.fileToken) {
      if (!pendingClientFile || value.fileToken !== pendingClientFile.token || Date.now() >= pendingClientFile.expires) {
        throw new Error('文件选择已失效，请重新选择')
      }
      if (value.ordinaryPackage !== true) throw new Error('请确认安装包不包含个人迁移数据')
      selected = pendingClientFile
    }
    const saved = await clientDownloads.save(value, selected?.source)
    if (selected && pendingClientFile === selected) pendingClientFile = undefined
    return saved
  })
  register('downloads:change', (event, value) => { authorizeReleaseAdmin(event); return clientDownloads.change(value.id, value.operation) })
  register('downloads:origin', (event, value) => { authorizeReleaseAdmin(event); return clientDownloads.saveOrigin(value) })
  register('remote:configure', async (event, value) => { authorizeSender(event); if(!accounts.find(desktopIdentity.accountId).admin) throw new Error('仅管理员可管理远程入口'); return remoteGateway.configure(value) })
  register('pet:status', async event => {
    authorizeSender(event)
    return { ...(await pets.status()), canManage: Boolean(accounts.find(desktopIdentity.accountId)?.admin) }
  })
  register('pet:act', async (event, action, value) => {
    authorizeSender(event)
    if (!accounts.find(desktopIdentity.accountId).admin) throw new Error('仅管理员可管理桌宠')
    return { ...(await pets.act(action, value)), canManage: true }
  })
  register('clipboard:copy', (event, text) => {
    authorizeSender(event)
    if (typeof text !== 'string' || text.length > 300000) throw new Error('复制内容无效或过长')
    return clipboard.writeText(text)
  })
  register('web:save', async (event, value) => { authorizeSender(event); return saveWebSettings(value) })
  register('web:test', async (event, value) => {
    authorizeSender(event)
    const attempts = value.settings.engine === 'auto' || value.settings.fallback ? 3 : 1
    const timeout = Math.min(90, Math.max(5, Number(value.settings.timeout) || 15)) * attempts * 1000 + 15000
    return backendRequest('/web/test', { settings: value.settings }, 'POST', timeout)
  })
  register('web:open', async (event, value) => {
    authorizeSender(event)
    const url = new URL(value)
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.href.length > 4000) throw new Error('来源链接无效')
    await shell.openExternal(url.href)
  })
  register('runtime:get', event => { authorizeSender(event); return currentRuntime() })
  register('document:open-original', (event, selection) => {
    authorizeSender(event)
    const target = currentRuntime()
    return openDocument(selection, {
      fetchOriginal: route => fetch(target.baseUrl + route, {
        headers: { Authorization: `Bearer ${target.token}` }, redirect: 'error', signal: AbortSignal.timeout(60000),
      }),
      root: path.join(app.getPath('userData'), 'opened-documents'),
      openPath: file => shell.openPath(file),
    })
  })
  register('credential:has', async (event, connectionId) => {
    authorizeSender(event)
    const result = await backendRequest(`/session/credentials/${encodeURIComponent(connectionId)}/status`)
    return result.has_key
  })
  register('credential:status', async (event, connectionId) => {
    authorizeSender(event)
    const status = await backendRequest(`/session/credentials/${encodeURIComponent(connectionId)}/status`)
    return { has_key: status.has_key, warning: currentWarnings()[connectionId] || '' }
  })
  register('connection:save', async (event, value) => {
    authorizeSender(event)
    return saveConnection(value)
  })
  register('connection:test', async (event, value) => {
    authorizeSender(event)
    const key = validatedKey(value.apiKey)
    const timeout = Math.min(600, Math.max(5, Number(value.connection.timeout) || 120)) * 1000 + 5000
    return backendRequest('/connections/test', { connection: value.connection, api_key: key }, 'POST', timeout)
  })
  register('connection:models', async (event, value) => {
    authorizeSender(event)
    const key = validatedKey(value.apiKey)
    const timeout = Math.min(600, Math.max(5, Number(value.connection.timeout) || 120)) * 1000 + 5000
    return backendRequest('/connections/models', { connection: value.connection, api_key: key }, 'POST', timeout)
  })
  register('data:open', async event => { authorizeSender(event); await shell.openPath(dataDirectory()) })
  register('workspace:choose', async event => {
    authorizeSender(event)
    if (!accounts.find(desktopIdentity.accountId).admin) throw new Error('仅本地管理员可选工作区')
    const result = await dialog.showOpenDialog({ title: '选择工作区', properties: ['openDirectory'] })
    return result.canceled ? '' : result.filePaths[0] || ''
  })
  /** Import explicitly pasted native files without exposing renderer filesystem access. */
  register('chat:paste-files', async (event, limit) => {
    authorizeSender(event)
    if (!Number.isInteger(limit) || limit < 1 || limit > 10) throw new Error('附件数量无效')
    if (process.platform !== 'win32') return []
    const formats = clipboard.availableFormats()
    const format = formats.find(value => value.toLowerCase() === 'cf_hdrop') || formats.find(value => value.toLowerCase() === 'filenamew')
    if (!format) return []
    const buffer = clipboard.readBuffer(format)
    if (buffer.length > 65536) throw new Error('剪贴板文件列表过长')
    let list = buffer
    if (format.toLowerCase() === 'cf_hdrop') {
      if (buffer.length < 20 || !buffer.readUInt32LE(16)) throw new Error('剪贴板文件列表编码不受支持')
      const offset = buffer.readUInt32LE(0)
      if (offset < 20 || offset >= buffer.length) throw new Error('剪贴板文件列表无效')
      list = buffer.subarray(offset)
    }
    const entries = list.toString('utf16le').split('\0').filter(Boolean)
    const files = entries.slice(0, limit)
    const fs = require('node:fs/promises')
    const results = []
    for (const file of files) {
      const name = path.basename(file)
      try {
        if (!/\.(png|jpe?g|webp|gif|pdf|docx|xlsx|xls|csv|tsv|md|markdown|txt)$/i.test(name)) throw new Error('不支持的附件格式')
        const handle = await fs.open(file, 'r')
        let bytes
        try {
          const stat = await handle.stat()
          const maximum = /\.(png|jpe?g|webp|gif)$/i.test(name) ? 10 * 1024 * 1024 : 50 * 1024 * 1024
          if (!stat.isFile() || stat.size < 1 || stat.size > maximum) throw new Error('文件为空、不是普通文件或超过大小限制')
          const data = Buffer.alloc(maximum + 1)
          let length = 0
          while (length < data.length) {
            const { bytesRead } = await handle.read(data, length, data.length - length, null)
            if (!bytesRead) break
            length += bytesRead
          }
          if (length > maximum) throw new Error('文件读取时超过大小限制')
          bytes = data.subarray(0, length)
        } finally { await handle.close() }
        const form = new FormData()
        form.append('file', new Blob([bytes]), name)
        const response = await fetch(currentRuntime().baseUrl + '/chat-attachments', { method: 'POST', headers: { Authorization: `Bearer ${currentRuntime().token}` }, body: form, signal: AbortSignal.timeout(180000) })
        const result = await response.json()
        if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : '文件上传失败')
        results.push({ name, attachment: result })
      } catch (error) { results.push({ name, error: String(error.message || '无法读取文件') }) }
    }
    if (entries.length > limit) results.push({ name: '其余剪贴板文件', error: `本次最多添加${limit}个文件，其余文件未添加` })
    return results
  })
  register('knowledge:open-folder', async (event, identity) => {
    authorizeSender(event)
    if (typeof identity !== 'string' || !/^[a-zA-Z0-9_-]{1,80}$/.test(identity)) throw new Error('知识目录标识无效')
    const libraries = await backendRequest('/knowledge/libraries')
    const library = libraries.find(item => item.id === identity)
    if (!library?.directory) throw new Error('知识目录不存在')
    const fs = require('node:fs/promises')
    const root = await fs.realpath(path.join(dataDirectory(), 'knowledge'))
    const target = await fs.realpath(library.directory)
    const relative = path.relative(root, target)
    if (!relative || relative.startsWith('..') || path.isAbsolute(relative)) throw new Error('目录超出知识库范围')
    const error = await shell.openPath(target)
    if (error) throw new Error('无法打开知识目录，请检查目录权限')
  })
}

/** Load packaged Vue assets from the same local origin used by streaming APIs. */
async function createWindow() {
  window = new BrowserWindow({
    show: !testHidden,
    width: 1280, height: 860, minWidth: 960, minHeight: 680,
    title: '渡鸦 Raven-Watcher', frame: false, icon: path.join(__dirname, 'assets/raven.ico'), backgroundColor: '#ffffff', autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, 'preload.cjs'), nodeIntegration: false, contextIsolation: true, sandbox: true, backgroundThrottling: false, offscreen: testHidden },
  })
  window.webContents.on('render-process-gone', (_event, details) => diagnostics.write('renderer_gone', { ...details, expected: quitting || quitInProgress }))
  window.on('unresponsive', () => diagnostics.write('window_unresponsive'))
  window.on('responsive', () => diagnostics.write('window_responsive'))
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  if (!app.isPackaged) {
    window.webContents.on('before-input-event', (event, input) => {
      if (input.type !== 'keyDown' || input.key !== 'F12') return
      event.preventDefault()
      if (input.isAutoRepeat) return
      if (window.webContents.isDevToolsOpened()) window.webContents.closeDevTools()
      else window.webContents.openDevTools({ mode: 'right', activate: false })
    })
  }
  window.webContents.on('will-navigate', (event, url) => {
    if (!isWorkspaceUrl(event.url || url, rendererUrl())) event.preventDefault()
  })
  window.webContents.session.setPermissionRequestHandler((_contents, _permission, callback) => callback(false))
  windowControls.attach()
  trustedRenderers.add(rendererUrl())
  await loadWorkspace(window, rendererUrl())
}

/** Gracefully close the ownership pipe, then terminate the owned process tree if necessary. */
async function stopBackend() {
  shuttingDown = true
  await pets?.close().catch(error => diagnostics.write('pet_shutdown_failed', { error }))
  pets = undefined
  await remoteGateway?.close()
  await accountHosts?.close()
  if (!backend || backend.exitCode !== null || !backend.pid) return
  const child = backend
  const exited = new Promise(resolve => child.once('exit', resolve))
  child.stdin.end('q')
  const ended = await Promise.race([exited.then(() => true), new Promise(resolve => setTimeout(() => resolve(false), 7000))])
  if (!ended) {
    if (process.platform === 'win32') {
      await new Promise(resolve => {
        const killer = spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' })
        killer.once('exit', resolve)
        killer.once('error', resolve)
      })
    } else child.kill('SIGKILL')
  }
}

/** Check every account and acquire its idle write gate before acknowledging a source restart. */
async function prepareDevelopmentRestart() {
  if (!runtime || !accountHosts || quitting || shuttingDown || siteBackupBusy) return { busy: true, reason: 'starting_or_stopping' }
  const hosts = await accountHosts.all()
  try {
    const targets = [...new Map([{ runtime }, ...hosts].map(host => [host.runtime.baseUrl, host])).values()]
    const results = await Promise.all(targets.map(async host => {
      const response = await fetch(host.runtime.baseUrl + '/diagnostics/restart', { method: 'POST', headers: { Authorization: `Bearer ${host.runtime.token}` }, signal: AbortSignal.timeout(3000) })
      if (!response.ok) throw new Error('无法确认账户任务状态')
      return response.json()
    }))
    const busy = results.some(item => item.busy) || accountHosts.count() !== hosts.length
    if (!busy) developmentDraining = true
    return { busy, active_tasks: results.reduce((sum, item) => sum + item.active_tasks, 0) }
  } catch (error) { diagnostics.write('restart_activity_unknown', { error }); return { busy: true, reason: 'activity_unknown' } }
}

if (!app.requestSingleInstanceLock()) app.quit()
else {
  if (managedDevelopment) {
    connectDevelopmentOwner(app, process.env.RAVEN_DEV_CONTROL_PIPE, prepareDevelopmentRestart, (event, details) => { if (event.startsWith('development_')) shutdownReason = event; diagnostics.write(event, details) })
  }
  app.on('second-instance', () => windowControls?.show())
  app.on('window-all-closed', () => { if (window) app.quit() })
  app.on('before-quit', event => {
    if (quitting) return
    event.preventDefault()
    if (quitInProgress) return
    quitInProgress = true
    diagnostics.write('shutdown_requested', { reason: shutdownReason })
    if (managedDevelopment) console.log(JSON.stringify({ event: 'raven-dev-stopping', reason: shutdownReason }))
    stopBackend().then(() => developmentRuntime?.dispose()).catch(error => diagnostics.write('desktop_shutdown_failed', { error }))
      .finally(() => { quitting = true; windowControls?.destroy(); if (shutdownReason === 'startup_failed') app.exit(1); else app.quit() })
  })
  app.whenReady().then(async () => {
    registerBridge()
    const seed = app.isPackaged && require('node:fs').existsSync(path.join(process.resourcesPath,'migration','seed.raven'))
    windowControls = registerWindowControls(() => window, authorizeFrame, () => app.quit(), seed ? () => {
      app.relaunch({args:[...process.argv.slice(1).filter(value => value !== '--import-bundled-data'),'--import-bundled-data']}); app.quit()
    } : undefined, () => siteBackupBusy || quitInProgress)
    let migrationChecked = false
    while (!quitting) {
      try {
        if (!migrationChecked) { await importBundledData(dataDirectory(),app.isPackaged ? process.resourcesPath : root,app.isPackaged,app.commandLine.hasSwitch('import-bundled-data')); migrationChecked = true }
        shuttingDown = false; await startBackend(); await initializeAccounts()
        pets = createPetManager({
          directory: path.join(app.getPath('userData'), 'desktop-pet'),
          runtimeDir: app.isPackaged ? path.join(process.resourcesPath, 'pet-node') : null,
          electronPath: app.isPackaged ? undefined : process.execPath,
          activity: async () => {
            const hosts = await accountHosts.all()
            const targets = [...new Map([{ runtime }, ...hosts].map(host => [host.runtime.baseUrl, host.runtime])).values()]
            const results = await Promise.allSettled(targets.map(async target => {
              const response = await fetch(target.baseUrl + '/desktop/pet-activity', {
                headers: { Authorization: `Bearer ${target.token}` }, signal: AbortSignal.timeout(1000),
              })
              if (!response.ok) throw new Error('任务状态读取失败')
              return (await response.json()).state
            }))
            const states = results.flatMap(result => result.status === 'fulfilled' ? [result.value] : [])
            return ['working', 'thinking', 'error', 'success'].find(state => states.includes(state)) || 'idle'
          },
        })
        await startRemoteAccess(); await createWindow()
        void pets.boot().catch(error => diagnostics.write('pet_startup_failed', { error }))
        if (managedDevelopment) console.log(JSON.stringify({ event: 'raven-dev-ready', pid: process.pid, backendPid: backend.pid, backendUrl: runtime.baseUrl, rendererUrl: rendererUrl() }))
        break
      }
      catch (error) {
        diagnostics.write('startup_failed', { error })
        await stopBackend()
        if (managedDevelopment) { console.error(`[raven-dev] ${error.message}`); shutdownReason = 'startup_failed'; app.quit(); break }
        const choice = await dialog.showMessageBox({ type: 'error', title: '应用启动失败', message: error.message, buttons: ['重试', '退出'], defaultId: 0, cancelId: 1 })
        if (choice.response !== 0) { app.quit(); break }
      }
    }
  })
}
}
