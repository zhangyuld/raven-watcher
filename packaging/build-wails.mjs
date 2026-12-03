import { execFile, spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { cp, lstat, mkdir, readFile, realpath, rename, rm } from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { promisify } from 'node:util'
import { resolveMakensis } from './nsis.mjs'

const root = fileURLToPath(new URL('..', import.meta.url))
const require = createRequire(import.meta.url)
const readCommand = promisify(execFile)
const flavor = process.argv[3]
const host = flavor === 'host' || flavor === 'host-dev'
const hostDev = flavor === 'host-dev'
const workspaceVitePort = 5174
const desktop = path.join(root, 'desktop', host ? 'wails-host' : 'wails-remote')
const go = process.env.RAVEN_GO_EXE || 'go'
const pathKey = Object.keys(process.env).find(key => key.toLowerCase() === 'path') || 'Path'
const buildEnv = { ...process.env }
if (process.env.RAVEN_GO_EXE) buildEnv[pathKey] = path.dirname(go) + path.delimiter + (process.env[pathKey] || '')
const mode = process.argv[2]
const appName = host ? 'Raven-Watcher-Host' : 'Raven-Watcher-Remote'
const config = JSON.parse(await readFile(path.join(root, 'package.json'), 'utf8'))
const version = config.version
const wailsModule = (await readFile(path.join(desktop, 'go.mod'), 'utf8')).match(/^\s*(?:require )?github\.com\/wailsapp\/wails\/v2 (v[\d.]+)$/m)?.[1]

/** Reuse local Go caches without overriding shell settings or values saved with go env -w. */
async function configureGo() {
  const options = { cwd: desktop, env: buildEnv, encoding: 'utf8' }
  const { stdout } = await readCommand(go, ['env', '-changed', '-json', 'GOPATH', 'GOMODCACHE', 'GOCACHE', 'GOPROXY'], options)
  const configured = JSON.parse(stdout)
  const projectModules = path.join(root, '.cache', 'wails-go-mirror', 'pkg', 'mod')
  if (!buildEnv.GOMODCACHE && !configured.GOMODCACHE && !configured.GOPATH && existsSync(projectModules)) {
    buildEnv.GOMODCACHE = projectModules
  }
  const projectBuild = path.join(root, '.cache', 'wails-go-build')
  if (!buildEnv.GOCACHE && !configured.GOCACHE && existsSync(projectBuild)) buildEnv.GOCACHE = projectBuild
  if (!buildEnv.GOPROXY && !configured.GOPROXY) {
    const moduleCache = await readCommand(go, ['env', 'GOMODCACHE'], options)
    const localProxy = pathToFileURL(path.join(moduleCache.stdout.trim(), 'cache', 'download')).href
    buildEnv.GOPROXY = `${localProxy}|https://proxy.golang.org|https://goproxy.cn|direct`
  }
}

/** Run one build step and report a missing host tool separately from a failed build. */
function run(binary, args, cwd, extraEnv = {}, missing = `找不到 ${binary}。请安装 Go 1.25 或更高版本，并确认 go 在 PATH 中。`) {
  return new Promise((resolve, reject) => {
    const child = spawn(binary, args, { cwd, env: { ...buildEnv, ...extraEnv }, stdio: 'inherit' })
    child.once('error', error => reject(new Error(error.code === 'ENOENT'
      ? missing
      : error.message)))
    child.once('exit', code => code === 0 ? resolve() : reject(new Error(`${binary} ${args.slice(0, 2).join(' ')} 执行失败 (${code})`)))
  })
}

/** Compile a single per-user setup executable from the staged host and its resources. */
async function buildHostInstaller(makensis, payload, release) {
  const artifact = path.join(release, `${appName}-${version}-x64-Setup.exe`)
  const stagedInstaller = path.join(payload, `installer-${process.pid}.exe`)
  await mkdir(release, { recursive: true })
  try {
    await run(makensis, [
      '/INPUTCHARSET', 'UTF8',
      `/DHOST_DIR=${payload}`, `/DOUTPUT_EXE=${stagedInstaller}`, `/DPRODUCT_VERSION=${version}`,
      `/DAPP_ICON=${path.join(root, 'desktop/assets/raven.ico')}`,
      path.join(root, 'packaging/wails-host-installer.nsi'),
    ], root, {}, '找不到 NSIS 编译器。请安装 NSIS 或通过 RAVEN_MAKENSIS_EXE 指定 makensis.exe。')
    await rename(stagedInstaller, artifact)
  } finally {
    await rm(stagedInstaller, { force: true })
  }
}

/** Stage the Vue bundle, Windows icons and the host's shared Python release manifest. */
async function stageAssets() {
  const npm = process.env.npm_execpath
  if (!npm) throw new Error('请通过 npm run 执行 Wails 构建')
  const dist = host ? path.join(root, 'frontend', 'dist') : path.join(desktop, 'dist')
  await run(process.execPath, [npm, 'run', 'build:frontend', '--', '--outDir', dist], root)
  const windows = path.join(desktop, 'build', 'windows')
  await mkdir(windows, { recursive: true })
  await Promise.all([
    cp(path.join(root, 'desktop/assets/raven.ico'), path.join(windows, 'icon.ico')),
    cp(path.join(root, 'desktop/assets/raven.png'), path.join(desktop, 'build/appicon.png')),
    ...(host ? [cp(path.join(root, 'desktop/python-portable-release.json'), path.join(desktop, 'build/python-portable-release.json'))] : []),
  ])
}

/** Serve live Vue assets on loopback while Wails owns its window and authenticated routes. */
async function runHostDevelopment(executable, directory) {
  const { createServer } = await import('vite')
  const vite = await createServer({
    configFile: path.join(root, 'frontend/vite.config.ts'),
    server: {
      host: '127.0.0.1',
      port: workspaceVitePort,
      strictPort: true,
      cors: false,
      fs: { allow: [path.join(root, 'frontend'), path.join(root, 'node_modules')] },
      hmr: { host: '127.0.0.1', clientPort: workspaceVitePort, protocol: 'ws' },
    },
  })
  try {
    await vite.listen()
    console.log(`Vue 热更新已启动（127.0.0.1:${workspaceVitePort}）`)
    await run(executable, [], directory, { RAVEN_WAILS_VITE_PORT: String(workspaceVitePort) })
  } finally {
    await vite.close()
  }
}

/** Stage first-party host resources using the installer's filters and generation rules. */
async function stageHostResources(output, release = false) {
  const layout = JSON.parse(await readFile(path.join(root, 'packaging/host-resources.json'), 'utf8'))
  const { stageGeneratedTools } = require('./stage-generated-tools.cjs')
  const resources = path.join(output, 'resources')
  const existing = await realpath(resources).catch(error => {
    if (error.code === 'ENOENT') return null
    throw error
  })
  if (existing) {
    if (existing !== path.join(await realpath(output), 'resources')) throw new Error('主机资源清理路径越界')
    await rm(existing, { recursive: true, force: true })
  }
  await mkdir(resources, { recursive: true })
  for (const resource of layout) {
    const destination = path.join(resources, resource.to)
    if (resource.to === 'tools/generated') {
      await stageGeneratedTools(root, destination)
      continue
    }
    const source = path.join(root, resource.from)
    const patterns = resource.filter || []
    await cp(source, destination, { recursive: true, filter: async file => {
      const relative = path.relative(source, file).split(path.sep).join('/')
      if (!relative) return true
      const metadata = await lstat(file)
      if (metadata.isSymbolicLink()) return false
      if (release && resource.to === 'skills') {
        const [, section, child] = relative.split('/')
        if (metadata.isDirectory()) return !section || section === 'references' || section === 'scripts'
        return section === 'SKILL.md' && !child
          || section === 'references' && relative.endsWith('.md')
          || section === 'scripts' && relative.endsWith('.py')
      }
      const matches = pattern => path.posix.matchesGlob(relative, pattern) ||
        (metadata.isDirectory() && path.posix.matchesGlob(relative + '/child', pattern))
      if (patterns.some(pattern => pattern[0] === '!' && matches(pattern.slice(1)))) return false
      const included = patterns.filter(pattern => pattern[0] !== '!')
      return !included.length || included.some(pattern => matches(pattern) ||
        (metadata.isDirectory() && pattern.startsWith(relative + '/')))
    } })
  }
}

if (process.platform !== 'win32' || process.arch !== 'x64') throw new Error('Wails 构建需要 Windows x64')
if (!['dev', 'pack', 'dist', 'test'].includes(mode) || !wailsModule) throw new Error('Wails 构建参数无效')

const makensis = host && mode === 'dist' ? await resolveMakensis(root, buildEnv) : null

await run(go, ['version'], desktop)
await configureGo()
if (mode !== 'test') {
  console.log('整理 Go 模块（go mod tidy）…')
  await run(go, ['mod', 'tidy'], desktop)
}
await stageAssets()
if (mode === 'test') {
  const options = {}
  if (host && !process.env.RAVEN_WAILS_TEST_RESOURCES) {
    const output = path.join(root, '.cache', 'wails-host-test')
    await mkdir(output, { recursive: true })
    await stageHostResources(output)
    options.RAVEN_WAILS_TEST_RESOURCES = path.join(output, 'resources')
  }
  await run(go, ['test', '-count=1', '-v', './...'], desktop, options)
  process.exit(0)
}
await run(go, ['run', `github.com/wailsapp/wails/v2/cmd/wails@${wailsModule}`,
  'build', '-platform', 'windows/amd64', '-skipbindings', '-trimpath', '-webview2', 'download',
  ...(mode === 'dev' ? ['-devtools'] : []),
  ...(mode === 'dev' && hostDev ? ['-ldflags', `-X main.workspaceVitePort=${workspaceVitePort}`] : []),
], desktop)
const executable = path.join(desktop, 'build/bin', appName + '.exe')
if (mode === 'dev' && !host) {
  await run(executable, [], desktop)
} else {
  const release = path.join(root, 'release', host ? 'wails-host' : 'wails-remote', version)
  const output = hostDev ? path.join(root, '.cache', 'wails-host-dev')
    : makensis ? path.join(root, '.cache', 'wails-host-package', version)
      : host ? path.join(release, 'win-unpacked') : release
  const stagedExecutable = path.join(output, appName + '.exe')
  await mkdir(output, { recursive: true })
  await cp(executable, stagedExecutable)
  if (host) await stageHostResources(output, mode === 'pack' || mode === 'dist')
  if (makensis) await buildHostInstaller(makensis, output, release)
  console.log(makensis ? release : output)
  if (mode === 'dev') await runHostDevelopment(stagedExecutable, output)
}
