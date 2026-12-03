/** Keep public client files separate from the host's data and administrator drafts. */
const fs = require('node:fs/promises')
const { createReadStream, createWriteStream } = require('node:fs')
const { pipeline } = require('node:stream/promises')
const { Transform } = require('node:stream')
const { randomUUID, createHash } = require('node:crypto')
const path = require('node:path')

const platforms = { 'windows-host': '.exe', 'windows-remote': '.exe', android: '.apk' }
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/

/** Project the public catalog without exposing private artifacts for showcases. */
function publicRelease(release) {
  const { id, published } = release
  const { artifact, title, platform, version, notes, publishedAt } = published
  const visibility = published.visibility ?? 'download'
  const metadata = { id, title, platform, version, notes, publishedAt, visibility }
  if (visibility === 'showcase' || !artifact) return metadata
  return { ...metadata, name: artifact.name, size: artifact.size, sha256: artifact.sha256,
    downloadPath: `/downloads/files/${id}/${artifact.id}` }
}

/** Decode one standard byte range for resumable downloads. */
function rangeFor(value, size) {
  const match = /^bytes=(\d*)-(\d*)$/.exec(value)
  if (!match || (!match[1] && !match[2])) return null
  const start = match[1] ? Number(match[1]) : Math.max(0, size - Number(match[2]))
  const end = match[1] && match[2] ? Math.min(Number(match[2]), size - 1) : size - 1
  return Number.isSafeInteger(start) && Number.isSafeInteger(end) && start <= end ? { start, end } : null
}

/** @param {string} hostDirectory */
function createClientDownloads(hostDirectory) {
  const directory = path.join(hostDirectory, 'client-downloads')
  const catalog = path.join(directory, 'catalog.json')
  let tail = Promise.resolve()

  /** Serialize administrative changes, including artifact replacements. */
  function serial(action) {
    const result = tail.then(action)
    tail = result.catch(() => {})
    return result
  }

  /** Read drafts and public snapshots from the committed catalog. */
  async function read() {
    try { return JSON.parse(await fs.readFile(catalog, 'utf8')) }
    catch (error) {
      if (error.code === 'ENOENT') return { origin: '', releases: [] }
      throw error
    }
  }

  /** Replace the catalog only after the selected artifact has been fully copied. */
  async function commit(data) {
    await fs.mkdir(directory, { recursive: true })
    const temporary = path.join(directory, randomUUID() + '.tmp')
    try {
      await fs.writeFile(temporary, JSON.stringify(data, null, 2), { flag: 'wx' })
      await fs.rename(temporary, catalog)
    } finally { await fs.unlink(temporary).catch(() => {}) }
  }

  /** Resolve a generated blob name within the dedicated downloads directory. */
  function blob(id) {
    if (typeof id !== 'string' || !uuid.test(id)) throw new Error('无效的安装包文件标识')
    return path.join(directory, id + '.bin')
  }

  /** Stage an installer and compute its integrity hash without buffering it in memory. */
  async function stage(source, platform) {
    const ext = path.extname(source).toLowerCase()
    const filename = path.basename(source)
    if (ext !== platforms[platform] || /with[\s_-]*data|带数据|迁移/i.test(source)) {
      throw new Error('请选择对应平台的普通安装包。带数据迁移包不可发布。')
    }
    const input = await fs.open(source, 'r')
    const id = randomUUID()
    const target = blob(id)
    try {
      const stat = await input.stat()
      const header = Buffer.alloc(4)
      await input.read(header, 0, header.length, 0)
      if (!stat.isFile() || stat.size < 4 || (ext === '.exe' ? header.toString('ascii', 0, 2) !== 'MZ' : header.readUInt32LE(0) !== 0x04034b50)) {
        throw new Error('安装包文件格式无效')
      }
      await fs.mkdir(directory, { recursive: true })
      const digest = createHash('sha256')
      let size = 0
      const hashStream = new Transform({ transform(chunk, _encoding, callback) {
        size += chunk.length
        digest.update(chunk)
        callback(null, chunk)
      } })
      await pipeline(input.createReadStream({ start: 0, autoClose: false }), hashStream, createWriteStream(target, { flags: 'wx' }))
      if (size !== stat.size) throw new Error('安装包在复制过程中发生变化，请重新选择')
      return { id, name: filename, size, sha256: digest.digest('hex') }
    } catch (error) {
      await fs.unlink(target).catch(() => {})
      throw error
    } finally { await input.close() }
  }

  /** Reclaim only generated blobs no longer used by any published release or draft. */
  async function discard(data, artifacts) {
    const retained = new Set(data.releases.flatMap(item => [item.draft?.artifact?.id, item.published?.artifact?.id]))
    await Promise.all(artifacts.filter(id => id && !retained.has(id)).map(id => fs.unlink(blob(id)).catch(() => {})))
  }

  /** Store validated release metadata and optionally clone an explicitly selected local file. */
  function save(value, source) {
    return serial(async () => {
      const data = await read()
      const item = value.id ? data.releases.find(release => release.id === value.id) : { id: randomUUID(), published: null }
      if (!item) throw new Error('安装包已移除，请刷新列表')
      const title = typeof value.title === 'string' ? value.title.trim() : ''
      const version = typeof value.version === 'string' ? value.version.trim() : ''
      const notes = typeof value.notes === 'string' ? value.notes.trim() : ''
      const visibility = value.visibility ?? 'download'
      if (!title || title.length > 80 || version.length > 32 || notes.length > 2000 || !Object.hasOwn(platforms, value.platform) || !['download', 'showcase'].includes(visibility)) {
        throw new Error('请填写有效的名称并选择平台和展示方式')
      }
      const previous = item.draft?.artifact
      const artifact = source ? await stage(source, value.platform) : previous || null
      if (visibility === 'download' && (!artifact || path.extname(artifact.name).toLowerCase() !== platforms[value.platform])) throw new Error('请为该平台选择安装包')
      item.draft = { title, version, platform: value.platform, notes, visibility, artifact }
      if (!value.id) data.releases.unshift(item)
      try { await commit(data) }
      catch (error) { if (source) await fs.unlink(blob(artifact.id)).catch(() => {}); throw error }
      await discard(data, [previous?.id])
      return data
    })
  }

  /** Publish the current draft, hide it, or remove both draft and public copy. */
  function change(id, operation) {
    return serial(async () => {
      const data = await read()
      const item = data.releases.find(entry => entry.id === id)
      if (!item || !['publish', 'unpublish', 'remove'].includes(operation)) throw new Error('安装包操作无效')
      const previous = item.published?.artifact?.id
      if (operation === 'remove') data.releases = data.releases.filter(entry => entry.id !== id)
      else if (operation === 'unpublish') item.published = null
      else {
        if (item.draft.visibility !== 'showcase') await fs.access(blob(item.draft.artifact.id))
        item.published = { ...item.draft, publishedAt: new Date().toISOString() }
      }
      await commit(data)
      await discard(data, [previous, item.draft.artifact?.id])
      return data
    })
  }

  /** Save a public origin for previewing and copying links on the local host. */
  function saveOrigin(raw) {
    return serial(async () => {
      const origin = typeof raw === 'string' ? raw.trim() : ''
      let url = null
      try { if (origin) url = new URL(origin) }
      catch { throw new Error('请输入有效的 HTTPS 站点地址') }
      if (url && (url.protocol !== 'https:' || url.username || url.password || url.pathname !== '/' || url.search || url.hash)) {
        throw new Error('请输入 HTTPS 站点地址，地址无需包含路径')
      }
      const data = await read()
      data.origin = url?.origin || ''
      await commit(data)
      return data
    })
  }

  /** Stream only the publicly published artifact matching both opaque identifiers. */
  async function download(req, res, releaseId, artifactId) {
    if (!uuid.test(releaseId) || !uuid.test(artifactId)) return false
    const item = (await read()).releases.find(entry => entry.id === releaseId &&
      entry.published?.visibility !== 'showcase' && entry.published?.artifact?.id === artifactId)
    if (!item) return false
    const artifact = item.published.artifact
    const file = blob(artifact.id)
    if ((await fs.realpath(file).catch(() => '')) !== path.join(await fs.realpath(directory), path.basename(file))) return false
    const handle = await fs.open(file, 'r').catch(() => null)
    if (!handle) return false
    try {
      const stat = await handle.stat()
      if (!stat.isFile() || stat.size !== artifact.size) return false
      const etag = `"${artifact.sha256}"`
      const range = req.headers.range && (!req.headers['if-range'] || req.headers['if-range'] === etag)
        ? rangeFor(req.headers.range, stat.size) : undefined
      if (range === null) {
        res.writeHead(416, { 'Content-Range': `bytes */${stat.size}` })
        res.end()
        return true
      }
      const encoded = encodeURIComponent(artifact.name).replace(/['()*]/g, character => '%' + character.charCodeAt(0).toString(16).toUpperCase())
      const ext = path.extname(artifact.name).toLowerCase()
      res.writeHead(range ? 206 : 200, {
        'Content-Type': 'application/octet-stream',
        'Content-Disposition': `attachment; filename="Raven-Watcher${ext}"; filename*=UTF-8''${encoded}`,
        'Cache-Control': 'no-store',
        'Accept-Ranges': 'bytes',
        'Content-Length': range ? range.end - range.start + 1 : stat.size,
        ETag: etag,
        ...(range ? { 'Content-Range': `bytes ${range.start}-${range.end}/${stat.size}` } : {}),
      })
      if (req.method === 'HEAD') res.end()
      else await pipeline(handle.createReadStream({ ...range, autoClose: false }), res)
      return true
    } finally { await handle.close() }
  }

  return { read, save, change, saveOrigin, download, listPublic: async () => (await read()).releases.filter(item => item.published).map(publicRelease) }
}

module.exports = { createClientDownloads }
