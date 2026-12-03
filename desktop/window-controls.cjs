/** Separate renderer close-to-tray from the OS taskbar's actual window close command. */
const { app, BrowserWindow, ipcMain, Menu, nativeImage, nativeTheme, Tray } = require('electron')
const { execFile } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')
const { promisify } = require('node:util')

const WM_SETTINGCHANGE = 0x001a
const execFileAsync = promisify(execFile)

/** Read the Windows shell preference even when app mode is configured separately. @returns {Promise<boolean>} */
async function readSystemDarkMode() {
  if (process.platform === 'win32') {
    try {
      const registry = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'reg.exe')
      const { stdout } = await execFileAsync(registry, [
        'query', 'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize',
        '/v', 'SystemUsesLightTheme',
      ], { windowsHide: true, timeout: 3000 })
      const value = /^\s*SystemUsesLightTheme\s+REG_DWORD\s+(0x[0-9a-f]+)\s*$/im.exec(stdout)?.[1]
      if (value) return Number(value) === 0
    } catch { /* Electron provides a fallback when the Windows preference is unavailable. */ }
  }
  return nativeTheme.shouldUseDarkColorsForSystemIntegratedUI ?? nativeTheme.shouldUseDarkColors
}

/** Own the tray, native window actions and this application's focus preferences. */
function registerWindowControls(getWindow, authorize, exit, importData, isBusy = () => false) {
  let tray
  let darkIcons = nativeTheme.shouldUseDarkColorsForSystemIntegratedUI ?? nativeTheme.shouldUseDarkColors
  let themeTimer, themeWindow, themeRevision = 0
  let blurTimer
  let pickerOpen = false
  let trayInteractionUntil = 0
  const preferences = path.join(app.getPath('userData'), 'window-preferences.json')
  let hideOnBlur = false
  try { hideOnBlur = JSON.parse(fs.readFileSync(preferences, 'utf8')).hideOnBlur === true } catch {}

  /** Persist the checked state before accepting it for this session. */
  function toggleHideOnBlur(item) {
    try {
      fs.writeFileSync(preferences + '.tmp', JSON.stringify({ hideOnBlur: item.checked }))
      fs.renameSync(preferences + '.tmp', preferences)
      hideOnBlur = item.checked
      cancelAutoHide()
    } catch (error) {
      item.checked = hideOnBlur
      console.error('无法保存托盘失焦设置', error.code)
    }
  }

  /** Clear any pending decision when focus or visibility changes. */
  function cancelAutoHide() {
    clearTimeout(blurTimer)
    blurTimer = undefined
  }

  /** Reuse close-to-tray behavior for native commands and optional focus loss. */
  function hide(window) {
    cancelAutoHide()
    window.setSkipTaskbar(true)
    window.hide()
  }

  /** Recheck focus after Electron has delivered activation to the next window. */
  function scheduleAutoHide(window) {
    cancelAutoHide()
    if (!hideOnBlur) return
    blurTimer = setTimeout(() => {
      blurTimer = undefined
      if (!hideOnBlur || getWindow() !== window || window.isDestroyed() || isBusy() || pickerOpen || Date.now() < trayInteractionUntil ||
          !window.isEnabled() || !window.isVisible() || window.isMinimized() || window.isFocused() ||
          BrowserWindow.getFocusedWindow()) return
      hide(window)
    }, 180)
  }
  /** Resolve the native image from bundled assets only. */
  function iconPath() {
    return path.join(__dirname, 'assets', darkIcons ? 'raven-dark.png' : 'raven.ico')
  }
  /** Keep the dark tray artwork at an appropriate size for Windows. */
  function trayIcon() {
    return darkIcons ? nativeImage.createFromPath(iconPath()).resize({ width: 32, height: 32 }) : iconPath()
  }
  /** Apply the most recent system preference to both shell surfaces. @param {number} revision */
  async function refreshIconTheme(revision) {
    const next = await readSystemDarkMode()
    if (revision !== themeRevision || next === darkIcons) return
    darkIcons = next
    const window = getWindow()
    if (window && !window.isDestroyed()) window.setIcon(iconPath())
    tray?.setImage(trayIcon())
  }
  /** Coalesce multiple native events for the same system settings change. */
  function scheduleIconTheme() {
    const revision = ++themeRevision
    clearTimeout(themeTimer)
    themeTimer = setTimeout(() => { void refreshIconTheme(revision) }, 100)
  }
  nativeTheme.on('updated', scheduleIconTheme)
  /** Restore a hidden or minimized main window. */
  function show() {
    cancelAutoHide()
    const window = getWindow()
    if (!window || window.isDestroyed()) return
    window.setSkipTaskbar(false)
    if (window.isMinimized()) window.restore()
    window.show(); window.focus()
  }
  /** Describe visibility using native focus, not renderer document visibility alone. */
  function state() {
    const window = getWindow()
    return { focused: !!window?.isFocused() && window.isVisible() && !window.isMinimized(), maximized: !!window?.isMaximized() }
  }
  /** Publish native changes for notification read detection and the restore icon. */
  function publish() { const window = getWindow(); if (window && !window.isDestroyed()) window.webContents.send('window:state', state()) }
  ipcMain.handle('window:state', event => { authorize(event); return state() })
  ipcMain.on('window:file-picker', (event, open) => {
    try { authorize(event) } catch { return }
    if (typeof open === 'boolean') pickerOpen = open
  })
  ipcMain.handle('window:action', (event, action) => {
    authorize(event)
    const window = getWindow()
    if (action === 'minimize') window.minimize()
    else if (action === 'maximize') { if (window.isMaximized()) window.unmaximize(); else window.maximize() }
    else if (action === 'hide') hide(window)
    else throw new Error('不支持的窗口操作')
  })
  /** Bind each newly created window and create the persistent tray only once. */
  function attach() {
    const window = getWindow()
    pickerOpen = false
    if (process.platform === 'win32' && themeWindow !== window) {
      if (themeWindow && !themeWindow.isDestroyed()) themeWindow.unhookWindowMessage(WM_SETTINGCHANGE)
      window.hookWindowMessage(WM_SETTINGCHANGE, scheduleIconTheme)
      themeWindow = window
    }
    window.setIcon(iconPath())
    scheduleIconTheme()
    for (const event of ['focus', 'blur', 'show', 'hide', 'minimize', 'restore', 'maximize', 'unmaximize']) window.on(event, publish)
    for (const event of ['focus', 'hide', 'minimize', 'closed']) window.on(event, cancelAutoHide)
    window.on('focus', () => { pickerOpen = false })
    window.on('blur', () => scheduleAutoHide(window))
    window.webContents.on('did-finish-load', () => { pickerOpen = false })
    window.webContents.on('render-process-gone', () => { pickerOpen = false })
    if (!tray) {
      tray = new Tray(trayIcon())
      tray.setToolTip('渡鸦 Raven-Watcher')
      tray.setContextMenu(Menu.buildFromTemplate([
        { label: '显示窗口', click: show },
        { label: '失焦时隐藏到托盘', type: 'checkbox', checked: hideOnBlur, click: toggleHideOnBlur },
        ...(importData ? [{ label: '重新导入随包数据…', click: importData }] : []),
        { type: 'separator' },
        { label: '退出程序', click: exit },
      ]))
      tray.on('click', show)
      tray.on('right-click', () => {
        trayInteractionUntil = Date.now() + 350
        cancelAutoHide()
      })
    }
  }
  /** Release native callbacks and discard pending icon refreshes on shutdown. */
  function destroy() {
    nativeTheme.off('updated', scheduleIconTheme)
    if (themeWindow && !themeWindow.isDestroyed()) themeWindow.unhookWindowMessage(WM_SETTINGCHANGE)
    clearTimeout(themeTimer)
    themeRevision++
    cancelAutoHide()
    tray?.destroy()
  }
  return { attach, show, destroy }
}
module.exports = { registerWindowControls }
