/** Save an authenticated original in a private cache and open it with the system association. */
const { createWriteStream } = require('node:fs')
const fs = require('node:fs/promises')
const path = require('node:path')
const { Readable, Transform } = require('node:stream')
const { pipeline } = require('node:stream/promises')

const extensions = new Set(['.pdf', '.docx', '.pptx', '.ppt', '.xlsx', '.xls', '.csv', '.tsv', '.md', '.markdown', '.txt', '.log', '.json', '.png', '.jpg', '.jpeg', '.gif', '.webp'])
const maxBytes = 50 * 1024 * 1024
const paths = new Map([
  ['attachment', ['/chat-attachments/', '/content']],
  ['artifact', ['/tool-artifacts/', '']],
])

/** Derive an allowed display name from the host response without accepting a filesystem path. */
function originalName(disposition) {
  const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(disposition || '')
  const ascii = /filename="([^"]+)"/i.exec(disposition || '')
  const name = (utf8 ? decodeURIComponent(utf8[1]) : ascii?.[1] || '').replace(/[\x00-\x1f<>:"/\\|?*]/g, '_').trim()
  const extension = path.extname(name).toLowerCase()
  if (!extensions.has(extension)) throw new Error('此文件格式无法使用本机应用打开，可下载原文件查看')
  const stem = name.slice(0, -extension.length).replace(/[. ]+$/g, '').slice(0, 90)
  const reserved = /^(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(?:\.|$)/i
  return `${!stem || reserved.test(stem) ? 'document' : stem}${extension}`
}

/** Clear older application-created copies while tolerating files still held open by Office. */
async function pruneCopies(root) {
  const expiry = Date.now() - 24 * 60 * 60 * 1000
  for (const entry of await fs.readdir(root, { withFileTypes: true })) {
    if (!entry.isDirectory() || !/^preview-[a-zA-Z0-9]{6}$/.test(entry.name)) continue
    const directory = path.join(root, entry.name)
    try {
      const info = await fs.lstat(directory)
      if (info.isDirectory() && info.mtimeMs < expiry) await fs.rm(directory, { recursive: true, force: true })
    } catch { /* The system application may still have the document open. */ }
  }
}

/** Fetch a fixed document route and hand a bounded temporary copy to the native shell. */
async function openDocument({ source, id } = {}, { fetchOriginal, root, openPath }) {
  const route = paths.get(source)
  if (!route || typeof id !== 'string' || !/^[0-9a-f]{32}$/.test(id)) throw new Error('文件标识无效')
  const response = await fetchOriginal(route[0] + id + route[1])
  let directory
  let opened = false
  try {
    if (!response.ok || !response.body) throw new Error(response.status === 401 ? '请先重新登录渡鸦' : '无法读取原文件')
    const name = originalName(response.headers.get('content-disposition'))
    if (Number(response.headers.get('content-length')) > maxBytes) throw new Error('原文件超过 50 MB，请下载后打开')
    await fs.mkdir(root, { recursive: true })
    await pruneCopies(root)
    directory = await fs.mkdtemp(path.join(root, 'preview-'))
    const target = path.join(directory, name)
    let size = 0
    const limit = new Transform({
      transform(chunk, _encoding, next) {
        size += chunk.length
        next(size > maxBytes ? new Error('原文件超过 50 MB，请下载后打开') : null, chunk)
      },
    })
    await pipeline(Readable.fromWeb(response.body), limit, createWriteStream(target, { flags: 'wx', mode: 0o600 }))
    if (process.platform === 'win32') await fs.writeFile(target + ':Zone.Identifier', '[ZoneTransfer]\r\nZoneId=3\r\n')
    const failure = await openPath(target)
    if (failure) throw new Error('系统未能打开此文件，请检查默认应用，或下载原文件查看')
    opened = true
  } finally {
    if (response.body && !response.body.locked) await response.body.cancel().catch(() => {})
    if (directory && !opened) await fs.rm(directory, { recursive: true, force: true }).catch(() => {})
  }
}

module.exports = { openDocument }
