/** Acquire the pinned, relocatable Windows Python distribution in the user's runtime directory. */
const { execFile } = require('node:child_process')
const { createHash } = require('node:crypto')
const { createWriteStream } = require('node:fs')
const fs = require('node:fs/promises')
const path = require('node:path')
const { Readable } = require('node:stream')
const { pipeline } = require('node:stream/promises')
const { promisify } = require('node:util')

const extract = promisify(execFile)
const { sha256: digest, sources, folder: releaseFolder } = require('../desktop/python-portable-release.json')
const archiveLimit = 64 * 1024 * 1024

/** Download and verify one source, giving stalled connections a bounded wait. @param {string} url @param {string} destination @param {typeof fetch} fetcher */
async function download(url, destination, fetcher) {
  const idle = new AbortController()
  const timeout = setTimeout(() => idle.abort(), 20000)
  const signal = AbortSignal.any([idle.signal, AbortSignal.timeout(90000)])
  try {
    const response = await fetcher(url, { signal })
    if (!response.ok || !response.body) {
      await response.body?.cancel()
      throw new Error('无法下载便携 Python，请检查网络后重试。')
    }
    const hash = createHash('sha256')
    let size = 0
    await pipeline(Readable.fromWeb(response.body), async function* (chunks) {
      for await (const chunk of chunks) {
        timeout.refresh()
        size += chunk.length
        if (size > archiveLimit) throw new Error('便携 Python 压缩包超出大小限制。')
        hash.update(chunk)
        yield chunk
      }
    }, createWriteStream(destination, { flags: 'wx' }), { signal })
    if (hash.digest('hex') !== digest) throw new Error('便携 Python 下载校验失败，请重试。')
  } finally { clearTimeout(timeout) }
}

/** Download from the release or its mirror, applying the same pinned hash to both. @param {string} destination @param {typeof fetch} fetcher */
async function downloadVerifiedPython(destination, fetcher) {
  let failure
  for (const source of sources) {
    try {
      await download(source, destination, fetcher)
      return
    } catch (error) {
      if (error.message.startsWith('便携 Python')) failure = error
      await fs.rm(destination, { force: true })
    }
  }
  throw failure || new Error('无法下载便携 Python，请检查网络后重试。')
}

/** Reuse a verified portable distribution, or stage and publish a new copy. @param {{directory: string, probe: (file: string) => Promise<string | undefined>, fetcher?: typeof fetch}} options @returns {Promise<string>} */
async function preparePortablePython({ directory, probe, fetcher = fetch }) {
  const home = path.join(directory, 'python-runtime', releaseFolder)
  const ready = path.join(home, 'ready.json')
  try {
    const { folder } = JSON.parse(await fs.readFile(ready, 'utf8'))
    if (/^download-[a-z0-9]+$/i.test(folder)) {
      const current = await probe(path.join(home, folder, 'python', 'python.exe'))
      if (current) return current
    }
  } catch { /* Recover a missing or incomplete portable runtime with a new attempt. */ }

  await fs.mkdir(home, { recursive: true })
  const folder = await fs.mkdtemp(path.join(home, 'download-'))
  try {
    const archive = path.join(folder, 'python.tar.gz')
    await downloadVerifiedPython(archive, fetcher)
    const tar = path.win32.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'tar.exe')
    try {
      await extract(tar, ['-xzf', archive, '-C', folder], { windowsHide: true, timeout: 120000 })
    } catch { throw new Error('无法解压便携 Python，请确认磁盘空间和系统解压工具可用。') }
    await fs.unlink(archive)
    const python = await probe(path.join(folder, 'python', 'python.exe'))
    if (!python) throw new Error('便携 Python 无法启动或缺少环境初始化模块。')
    const pending = path.join(folder, 'ready.json')
    await fs.writeFile(pending, JSON.stringify({ folder: path.basename(folder) }), { flag: 'wx' })
    await fs.rename(pending, ready)
    return python
  } catch (error) {
    // Reclaim only this attempt's uniquely named directory under its resolved cache.
    const actual = await fs.realpath(folder).catch(() => '')
    if (actual && path.dirname(actual) === await fs.realpath(home) && /^download-[a-z0-9]+$/i.test(path.basename(actual))) {
      await fs.rm(actual, { recursive: true, force: true }).catch(() => {})
    }
    throw error
  }
}

module.exports = { preparePortablePython }
