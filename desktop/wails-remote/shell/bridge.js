(() => {
  const noticePath = '/remote/task-notices'
  const controller = new AbortController()
  const noticeListeners = new Set()
  let recipient = ''
  let cursor = ''

  /** Read the native window state using the Wails runtime. */
  async function getWindowState() {
    return { focused: document.hasFocus(), maximized: await window.runtime.WindowIsMaximised() }
  }

  /** Keep the existing Vue desktop bridge interoperable with the Wails shell. */
  window.ravenRemoteDesktop = {
    mode: 'local',
    async windowAction(action) {
      const method = { minimize: 'WindowMinimise', maximize: 'WindowToggleMaximise', hide: 'WindowHide' }[action]
      if (!method) throw new Error('窗口操作不支持')
      window.runtime[method]()
    },
    getWindowState,
    onWindowState(listener) {
      const refresh = () => { void getWindowState().then(listener).catch(() => {}) }
      const events = ['focus', 'blur', 'resize']
      for (const name of events) window.addEventListener(name, refresh)
      return () => { for (const name of events) window.removeEventListener(name, refresh) }
    },
    onTaskNoticeOpen(listener) {
      noticeListeners.add(listener)
      return () => noticeListeners.delete(listener)
    },
    async openOriginalDocument(selection) {
      const response = await fetch('/raven-native/open-original', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(selection), signal: AbortSignal.timeout(65000),
      })
      if (!response.ok) throw new Error((await response.json()).detail)
    },
    async serviceAction(action) {
      if (action === 'address') {
        location.assign('/?connection=1')
        return
      }
      if (action !== 'reconnect') throw new Error('服务操作不可用')
      await window.go.main.App.Reconnect()
      return true
    },
  }

  /** Reuse the gateway's authenticated long poll while the window is in the tray. */
  async function monitorNotices() {
    const { signal } = controller
    while (!signal.aborted) {
      try {
        const params = cursor ? '?after=' + encodeURIComponent(cursor) : ''
        const response = await fetch(noticePath + params, {
          cache: 'no-store', redirect: 'error',
          signal: AbortSignal.any([signal, AbortSignal.timeout(25000)]),
        })
        if (response.status === 401) { recipient = ''; cursor = '' }
        if (response.ok) {
          const next = await response.json()
          if (next.recipient !== recipient) cursor = ''
          recipient = next.recipient
          for (const event of next.events) {
            if (signal.aborted) return
            await window.go.main.App.ShowNotice({ ...event, recipient })
            cursor = event.cursor
          }
          continue
        }
      } catch { /* Recheck the current session after a temporary outage. */ }
      if (!signal.aborted) await new Promise(resolve => setTimeout(resolve, 6000))
    }
  }

  window.addEventListener('DOMContentLoaded', () => {
    window.runtime.EventsOn('raven:notice-activation', async notice => {
      if (!notice?.recipient || !notice?.conversation) return
      try {
        const response = await fetch(noticePath + '?wait=0', { cache: 'no-store', signal: AbortSignal.timeout(5000) })
        if (!response.ok || (await response.json()).recipient !== notice.recipient) return
        window.runtime.WindowShow()
        for (const listener of noticeListeners) listener(notice.conversation)
      } catch { /* Stale notifications cannot open another user's conversation. */ }
    })
    void monitorNotices()
  }, { once: true })
  window.addEventListener('pagehide', () => controller.abort(), { once: true })

  document.addEventListener('click', event => {
    const link = event.target instanceof Element && event.target.closest('a[href]')
    if (!link) return
    if (link.origin === location.origin && link.pathname === '/download') {
      event.preventDefault()
      void window.go.main.App.OpenDownload()
    } else if (link.origin !== location.origin && ['http:', 'https:'].includes(link.protocol)) {
      event.preventDefault()
      window.runtime.BrowserOpenURL(link.href)
    }
  })
})()
