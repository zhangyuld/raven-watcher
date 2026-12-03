/** Start a domain-free Quick Tunnel only after the local Raven gateway is ready. */
import { spawn } from 'node:child_process'
import { access, readFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { mainDataDirectory } from '../desktop/data-paths.cjs'

/** Resolve an executable without shell interpolation or changes to the user's PATH. @param {string} value @returns {Promise<string>} */
async function executable(value) {
  if (path.isAbsolute(value) || value.includes('/') || value.includes('\\')) { await access(value); return path.resolve(value) }
  for (const folder of (process.env.PATH ?? '').split(path.delimiter)) {
    const candidate = path.join(folder, process.platform === 'win32' && !value.endsWith('.exe') ? value + '.exe' : value)
    try { await access(candidate); return candidate } catch { /* Check the next PATH entry. */ }
  }
  throw new Error('找不到cloudflared，请加入PATH或使用 --cloudflared "完整的cloudflared.exe路径"')
}

/** Validate command options before reading device-local preferences. @param {string[]} args @returns {{port?:number,cloudflared:string,check:boolean,help:boolean}} */
export function parseQuickOptions(args) {
  /** @type {{port?:number,cloudflared:string,check:boolean,help:boolean}} */
  const options = { cloudflared: process.env.CLOUDFLARED_PATH || 'cloudflared', check: false, help: false }
  for (let index = 0; index < args.length; index++) {
    const name = args[index]
    if (name === '--check') options.check = true
    else if (name === '--help') options.help = true
    else if (name === '--port' || name === '--cloudflared') {
      const value = args[++index]
      if (!value || value.startsWith('--')) throw new Error(`${name}缺少参数`)
      if (name === '--cloudflared') options.cloudflared = value
      else { const port = Number(value); if (!/^\d+$/.test(value) || !Number.isInteger(port) || port < 1024 || port > 65535) throw new Error('端口需为1024–65535'); options.port = port }
    } else throw new Error(`不支持的参数：${name}`)
  }
  return options
}

/** Use the saved default-profile listener port when no explicit port is supplied. @returns {Promise<number>} */
async function savedPort() {
  if (!process.env.APPDATA) return 8765
  try { const value = JSON.parse(await readFile(path.join(mainDataDirectory(process.env.APPDATA), 'remote-access.json'), 'utf8')); if (Number.isInteger(value.port) && value.port >= 1024 && value.port <= 65535) return value.port } catch { /* Unconfigured profiles use the app default. */ }
  return 8765
}

/** Prepare and run only the explicitly requested Quick Tunnel; never log in or change DNS. @param {string[]} args @returns {Promise<void>} */
export async function startQuick(args) {
  const options = parseQuickOptions(args)
  if (options.help) { console.log('默认启动：npm run tunnel:quick\n自定义参数：node tunnel/start-quick.mjs [--port 8765] [--cloudflared "完整路径"] [--check]'); return }
  const program = await executable(options.cloudflared)
  const target = `http://127.0.0.1:${options.port ?? await savedPort()}`
  try {
    const response = await fetch(target + '/remote/session', { signal: AbortSignal.timeout(5000) })
    const data = await response.json()
    if (!(response.status === 401 && data.detail === '请登录渡鸦') && !(response.ok && data.web === true)) throw new Error('not-raven')
  } catch { throw new Error(`渡鸦浏览器入口未就绪：${target}。请先启动渡鸦并在通用设置启用浏览器访问；自定义数据目录请使用 --port 指定端口。`) }
  const config = fileURLToPath(new URL('./quick.yml', import.meta.url))
  const argumentsList = ['tunnel', '--config', config, '--url', target]
  console.log(`目标：${target}；使用Quick Tunnel，无需域名、登录、cert.pem或Tunnel凭据。`)
  if (options.check) { console.log('检查通过，未启动公网Tunnel。'); return }
  console.log('手机打开下方cloudflared输出的https://…trycloudflare.com地址，输入渡鸦访问密码。Ctrl+C停止；下次启动地址可能变化。')
  const child = spawn(program, argumentsList, { stdio: 'inherit', windowsHide: true })
  /** Stop only the cloudflared process owned by this launcher. */
  const stop = () => { if (child.exitCode === null && !child.killed) child.kill() }
  process.once('SIGINT', stop); process.once('SIGTERM', stop); process.once('exit', stop)
  try {
    const code = await new Promise((resolve, reject) => { child.once('error', reject); child.once('close', resolve) })
    if (typeof code === 'number' && code !== 0) process.exitCode = code
  } finally { process.removeListener('SIGINT', stop); process.removeListener('SIGTERM', stop); process.removeListener('exit', stop) }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  startQuick(process.argv.slice(2)).catch(error => { console.error(error.message); process.exitCode = 1 })
}
