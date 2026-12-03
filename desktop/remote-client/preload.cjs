const { contextBridge, ipcRenderer } = require('electron')

/** Tell the main process when Chromium's native file dialog owns the focus. */
function reportFilePicker(event) {
  const input = event.target
  if (input instanceof HTMLInputElement && input.type === 'file' && !event.defaultPrevented) {
    ipcRenderer.send('window:file-picker', event.type === 'click')
  }
}
for (const event of ['click', 'change', 'cancel']) window.addEventListener(event, reportFilePicker, true)

const windowControls = {
  windowAction: action => ipcRenderer.invoke('window:action', action),
  getWindowState: () => ipcRenderer.invoke('window:state'),
  onWindowState: callback => {
    const listener = (_event, state) => callback(state)
    ipcRenderer.on('window:state', listener)
    return () => ipcRenderer.removeListener('window:state', listener)
  },
}

if (location.protocol === 'file:') {
  contextBridge.exposeInMainWorld('ravenServerSetup', {
    address: () => ipcRenderer.invoke('remote-client:address'),
    connect: (address, mode) => ipcRenderer.invoke('remote-client:connect', address, mode),
    windowAction: windowControls.windowAction,
  })
} else if (location.protocol === 'https:' || (location.protocol === 'raven-remote:' && location.host === 'workspace')) {
  contextBridge.exposeInMainWorld('ravenRemoteDesktop', {
    ...windowControls,
    mode: location.protocol === 'raven-remote:' ? 'local' : 'web',
    onTaskNoticeOpen: callback => {
      const listener = (_event, conversationId) => callback(conversationId)
      ipcRenderer.on('task-notice:open', listener)
      return () => ipcRenderer.removeListener('task-notice:open', listener)
    },
    serviceAction: action => ipcRenderer.invoke('remote-client:service', action),
    openOriginalDocument: selection => ipcRenderer.invoke('document:open-original', selection),
    petStatus: () => ipcRenderer.invoke('remote-client:pet-status'),
    petAct: (action, value) => ipcRenderer.invoke('remote-client:pet-act', action, value),
  })
}
