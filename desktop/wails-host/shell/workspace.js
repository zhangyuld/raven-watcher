(() => {
  const host = window.go.main.Host
  const localURL = url => new URL(url, location.origin).href

  /** Read the Wails window state using the renderer's current focus. */
  async function getWindowState() {
    return { focused: document.hasFocus(), maximized: await window.runtime.WindowIsMaximised() }
  }

  window.desktop = {
    wailsHost: true,
    accountState: async () => {
      const state = await host.AccountState()
      return { ...state, workspaceUrl: localURL(state.workspaceUrl) }
    },
    accountLogin: async value => {
      const result = await host.AccountLogin(value)
      return { ...result, workspaceUrl: localURL(result.workspaceUrl) }
    },
    accountLogout: async () => localURL(await host.AccountLogout()),
    accountList: () => host.AccountList(),
    accountCreate: value => host.AccountCreate(value),
    accountUpdate: value => host.AccountUpdate(value),
    accountModeration: value => host.AccountModeration(value),
    accountRename: value => host.AccountRename(value),
    accountDelete: value => host.AccountDelete(value),
    exportSiteBackup: password => host.ExportSiteBackup(password),
    previewSiteBackup: password => host.PreviewSiteBackup(password),
    cancelSiteBackup: token => host.CancelSiteBackup(token),
    importSiteBackup: async selection => {
      const result = await host.ImportSiteBackup(selection)
      if (result) location.replace('/')
      return result
    },
    remoteStatus: () => host.RemoteStatus(),
    configureRemote: value => host.ConfigureRemote(value),
    importClipboardFiles: limit => host.ImportClipboardFiles(limit),
    chooseChatAttachments: limit => host.ChooseChatAttachments(limit),
    getRuntime: () => host.GetRuntime(),
    saveConnection: value => host.SaveConnection(value),
    testConnection: value => host.TestConnection(value),
    listModels: value => host.ListModels(value),
    hasApiKey: async id => (await host.CredentialStatus(id)).has_key,
    credentialStatus: id => host.CredentialStatus(id),
    saveWebSettings: value => host.SaveWebSettings(value),
    testWebSettings: value => host.TestWebSettings(value),
    openSource: url => host.OpenSource(url),
    chooseWorkspace: () => host.ChooseWorkspace(),
    openDataFolder: () => host.OpenDataFolder(),
    openKnowledgeFolder: identity => host.OpenKnowledgeFolder(identity),
    clientDownloads: {
      read: () => host.ReadClientDownloads(),
      choose: () => host.ChooseClientInstaller(),
      save: value => host.SaveClientRelease(value),
      change: value => host.ChangeClientRelease(value),
      saveOrigin: origin => host.SaveClientDownloadOrigin(origin),
    },
    copyText: async text => { await window.runtime.ClipboardSetText(text) },
    async windowAction(action) {
      if (action === 'minimize') window.runtime.WindowMinimise()
      else if (action === 'maximize') window.runtime.WindowToggleMaximise()
      else if (action === 'hide') window.runtime.WindowHide()
      else throw new Error('窗口操作不支持')
    },
    getWindowState,
    onTaskNoticeOpen: listener => window.runtime.EventsOn('task-notice:open', listener),
    onWindowState(listener) {
      const refresh = () => { void getWindowState().then(listener).catch(() => {}) }
      const events = ['focus', 'blur', 'resize']
      for (const event of events) window.addEventListener(event, refresh)
      return () => { for (const event of events) window.removeEventListener(event, refresh) }
    },
  }
})()
