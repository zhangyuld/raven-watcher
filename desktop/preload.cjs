/** Sandboxed renderer bridge with fixed channels and no generic IPC exposure. */
const { contextBridge, ipcRenderer } = require('electron')

/** Tell the main process when Chromium's native file dialog owns the focus. */
function reportFilePicker(event) {
  const input = event.target
  if (input instanceof HTMLInputElement && input.type === 'file' && !event.defaultPrevented) {
    ipcRenderer.send('window:file-picker', event.type === 'click')
  }
}
for (const event of ['click', 'change', 'cancel']) window.addEventListener(event, reportFilePicker, true)

contextBridge.exposeInMainWorld('desktop', {
  accountState: () => ipcRenderer.invoke('account:state'),
  accountLogin: value => ipcRenderer.invoke('account:login', value),
  accountLogout: () => ipcRenderer.invoke('account:logout'),
  accountList: () => ipcRenderer.invoke('account:list'),
  accountCreate: value => ipcRenderer.invoke('account:create', value),
  accountUpdate: value => ipcRenderer.invoke('account:update', value),
  accountModeration: value => ipcRenderer.invoke('account:moderation', value),
  accountRename: value => ipcRenderer.invoke('account:rename', value),
  accountDelete: value => ipcRenderer.invoke('account:delete', value),
  exportSiteBackup: () => ipcRenderer.invoke('site-backup:export'),
  previewSiteBackup: () => ipcRenderer.invoke('site-backup:preview'),
  importSiteBackup: selection => ipcRenderer.invoke('site-backup:import', selection),
  cancelSiteBackup: token => ipcRenderer.invoke('site-backup:cancel', token),
  openRollbackBackups: () => ipcRenderer.invoke('site-backup:open-rollback'),
  cleanRollbackBackups: () => ipcRenderer.invoke('site-backup:clean-rollback'),
  /** Inspect and change browser access only from the trusted desktop renderer. */
  remoteStatus: () => ipcRenderer.invoke('remote:status'),
  configureRemote: value => ipcRenderer.invoke('remote:configure', value),
  /** Read and manage the desktop pet through fixed native commands. */
  petStatus: () => ipcRenderer.invoke('pet:status'),
  petAct: (action, value) => ipcRenderer.invoke('pet:act', action, value),
  /** Import files only after the user explicitly pastes into the chat input. */
  importClipboardFiles: limit => ipcRenderer.invoke('chat:paste-files', limit),
  /** Invoke a whitelisted native action; hide never closes the window. */
  windowAction: action => ipcRenderer.invoke('window:action', action),
  onTaskNoticeOpen: callback => {
    const listener = (_event, conversationId) => callback(conversationId)
    ipcRenderer.on('task-notice:open', listener)
    return () => ipcRenderer.removeListener('task-notice:open', listener)
  },
  /** Read initial native visibility for message read detection. */
  getWindowState: () => ipcRenderer.invoke('window:state'),
  /** Subscribe to native focus/maximize events and return a disposer. */
  onWindowState: callback => {
    const listener = (_event, state) => callback(state)
    ipcRenderer.on('window:state', listener)
    return () => ipcRenderer.removeListener('window:state', listener)
  },
  /** Save keyless search preferences without changing model credentials. */
  saveWebSettings: params => ipcRenderer.invoke('web:save', params),
  /** Test a draft search endpoint without saving. */
  testWebSettings: params => ipcRenderer.invoke('web:test', params),
  /** Open an explicitly clicked HTTP(S) source in the system browser. */
  openSource: url => ipcRenderer.invoke('web:open', url),
  /** Copy user-selected code without granting renderer filesystem or native access. */
  copyText: text => ipcRenderer.invoke('clipboard:copy', text),
  /** Get the current process-local backend connection. */
  getRuntime: () => ipcRenderer.invoke('runtime:get'),
  /** Open an authenticated original with the local system association. */
  openOriginalDocument: selection => ipcRenderer.invoke('document:open-original', selection),
  /** Atomically save a connection and its optional OS-encrypted credential. */
  saveConnection: params => ipcRenderer.invoke('connection:save', params),
  /** Test a draft using an ephemeral credential, without changing saved configuration. */
  testConnection: params => ipcRenderer.invoke('connection:test', params),
  /** Read grouped models from a draft endpoint without persisting its key. */
  listModels: params => ipcRenderer.invoke('connection:models', params),
  /** Check one connection's credential availability without reading its contents. */
  hasApiKey: connectionId => ipcRenderer.invoke('credential:has', connectionId),
  /** Return a recoverable failure message alongside in-memory credential availability. */
  credentialStatus: connectionId => ipcRenderer.invoke('credential:status', connectionId),
  /** Open the application-owned data folder for local tools and skills. */
  openDataFolder: () => ipcRenderer.invoke('data:open'),
  chooseWorkspace: () => ipcRenderer.invoke('workspace:choose'),
  clientDownloads: {
    read: () => ipcRenderer.invoke('downloads:read'),
    choose: () => ipcRenderer.invoke('downloads:choose'),
    save: value => ipcRenderer.invoke('downloads:save', value),
    change: value => ipcRenderer.invoke('downloads:change', value),
    saveOrigin: origin => ipcRenderer.invoke('downloads:origin', origin),
  },
  /** Open only a registered knowledge root or collection directory. */
  openKnowledgeFolder: identity => ipcRenderer.invoke('knowledge:open-folder', identity),
})
