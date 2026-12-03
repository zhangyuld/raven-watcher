/** Development-only renderer selection; packaged apps always use their owned backend origin. */

/** Accept only an explicit IPv4 loopback Vite root without credentials or navigation parameters. @param {boolean} packaged @param {string | undefined} value @returns {string} */
function developmentUrl(packaged, value) {
  if (packaged || !value) return ''
  const url = new URL(value)
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port || url.username || url.password || url.pathname !== '/' || url.search || url.hash) throw new Error('开发页面必须为带端口的 http://127.0.0.1:<port>/ 地址')
  return url.href
}
module.exports = { developmentUrl }

/** Connect only to the owning launcher's private local pipe and quit if that owner disappears. @param {Electron.App} app @param {string} endpoint */
function connectDevelopmentOwner(app, endpoint, prepareRestart, record = () => {}) {
  const path = require('node:path'), os = require('node:os')
  const prefix = '\\\\.\\pipe\\raven-development-'
  const valid = typeof endpoint === 'string' && (process.platform === 'win32'
    ? endpoint.startsWith(prefix) && /^[a-zA-Z0-9-]+$/.test(endpoint.slice(prefix.length))
    : path.dirname(endpoint) === os.tmpdir() && /^raven-development-[a-zA-Z0-9-]+\.sock$/.test(path.basename(endpoint)))
  if (!valid) throw new Error('开发进程控制管道无效')
  const connection = require('node:net').createConnection(endpoint)
  connection.on('connect', () => connection.write(`hello ${process.pid}\n`))
  const commands = require('node:readline').createInterface({ input: connection })
  commands.on('line', command => {
    if (command === 'quit') { record('development_stop_requested'); app.quit() }
    else if (command.startsWith('prepare-restart ') && prepareRestart) {
      const id = command.slice('prepare-restart '.length)
      if (!/^[a-f0-9-]{36}$/.test(id)) return
      Promise.resolve().then(prepareRestart).then(result => { if (!connection.destroyed) connection.write('restart-status ' + JSON.stringify({ id, ...result }) + '\n') }).catch(() => { if (!connection.destroyed) connection.write('restart-status ' + JSON.stringify({ id, busy: true, reason: 'activity_unknown' }) + '\n') })
    }
  })
  connection.on('error', error => { record('development_owner_error', { error }); console.error('[dev] 无法连接开发父进程，正在退出。'); app.quit() })
  connection.on('close', () => { record('development_owner_closed'); app.quit() })
  return connection
}
module.exports.connectDevelopmentOwner = connectDevelopmentOwner
