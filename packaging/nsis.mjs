import { execFile } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, realpath, rename, rm, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { promisify } from 'node:util'

const run = promisify(execFile)
const release = 'nsis-3.13'
const sha256 = 'ba63dffc4410ee89193e1cb5a41989991bd77c61068da17e3156d136b7b0b3d8'
const sources = [
  `https://downloads.sourceforge.net/project/nsis/NSIS%203/3.13/${release}.zip`,
  `https://master.dl.sourceforge.net/project/nsis/NSIS%203/3.13/${release}.zip`,
]

/** Check that a candidate is an available NSIS compiler before building the app. */
async function isCompiler(candidate, options) {
  if (!existsSync(candidate)) return false
  try {
    const { stdout } = await run(candidate, ['/VERSION'], { ...options, timeout: 5000 })
    return /^v?\d+\.\d+/i.test(stdout.trim())
  } catch {
    return false
  }
}

/** Fetch the pinned archive, accepting a mirror only if it supplies identical bytes. */
async function downloadArchive() {
  const errors = []
  for (const source of sources) {
    try {
      const response = await fetch(source, { signal: AbortSignal.timeout(20000) })
      if (!response.ok) throw new Error(`HTTP ${response.status}`)
      const archive = Buffer.from(await response.arrayBuffer())
      if (createHash('sha256').update(archive).digest('hex') !== sha256) throw new Error('SHA-256 校验失败')
      return archive
    } catch (error) {
      errors.push(`${new URL(source).hostname}: ${error.cause?.code || error.message}`)
    }
  }
  throw new Error(`无法准备便携 NSIS（${errors.join('；')}）。请检查网络，或用 RAVEN_MAKENSIS_EXE 指定本机编译器。`)
}

/** Prefer an explicit or installed compiler before preparing the repository cache. */
export async function resolveMakensis(root, env) {
  const options = { cwd: root, env, windowsHide: true }
  const pathKey = Object.keys(env).find(key => key.toLowerCase() === 'path')
  const pathFolders = (env[pathKey] || '').split(path.delimiter).map(folder => folder.replace(/^"|"$/g, '')).filter(path.isAbsolute)
  if (env.RAVEN_MAKENSIS_EXE) {
    const selected = env.RAVEN_MAKENSIS_EXE
    const candidates = [path.resolve(root, selected)]
    if (path.basename(selected) === selected) candidates.push(...pathFolders.map(folder => path.join(folder, selected)))
    for (const candidate of candidates) {
      if (await isCompiler(candidate, options)) return candidate
    }
    throw new Error('RAVEN_MAKENSIS_EXE 指定的 NSIS 编译器不可用，请检查路径。')
  }

  const systemFolders = [env['ProgramFiles(x86)'], env.ProgramFiles]
    .filter(Boolean).map(folder => path.join(folder, 'NSIS'))
  for (const folder of [...new Set([...systemFolders, ...pathFolders])]) {
    const candidate = path.join(folder, 'makensis.exe')
    if (await isCompiler(candidate, options)) return candidate
  }

  const cacheDir = path.join(root, '.cache', 'nsis')
  const portable = path.join(cacheDir, release)
  const compiler = path.join(portable, 'makensis.exe')
  const include = path.join(portable, 'Include', 'MUI2.nsh')
  if (existsSync(include) && await isCompiler(compiler, options)) return compiler

  console.log(`下载便携 NSIS ${release.slice(5)}（仅首次打包）…`)
  const archive = await downloadArchive()
  await mkdir(cacheDir, { recursive: true })
  const cache = await realpath(cacheDir)
  if (cache !== path.join(await realpath(root), '.cache', 'nsis')) throw new Error('NSIS 缓存目录超出项目范围。')
  const staging = await mkdtemp(path.join(cache, '.extract-'))
  try {
    const file = path.join(staging, `${release}.zip`)
    await writeFile(file, archive)
    await run('tar.exe', ['-xf', file, '-C', staging], options)
    const unpacked = path.join(staging, release)
    if (!existsSync(path.join(unpacked, 'Include', 'MUI2.nsh')) ||
      !await isCompiler(path.join(unpacked, 'makensis.exe'), options)) {
      throw new Error('官方便携 NSIS 解压后缺少可用的编译器或头文件。')
    }
    const target = path.join(cache, release)
    try {
      await rename(unpacked, target)
    } catch (error) {
      if (!existsSync(include) || !await isCompiler(compiler, options)) {
        throw new Error(`无法写入 NSIS 缓存：${target}（${error.code}）。请检查缓存目录，或指定 RAVEN_MAKENSIS_EXE。`, { cause: error })
      }
    }
    return compiler
  } finally {
    const actual = await realpath(staging)
    if (actual === staging && path.dirname(actual) === cache) await rm(actual, { recursive: true, force: true })
  }
}
