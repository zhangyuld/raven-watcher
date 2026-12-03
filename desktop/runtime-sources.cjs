/** Keep bundled skill and tool sources separate from the live development checkout. */
const fs = require('node:fs/promises')
const path = require('node:path')

/** @param {string} project @param {string} temporary @returns {Promise<{root: string, dispose: () => Promise<void>}>} */
async function stageRuntimeSources(project, temporary) {
  const parent = await fs.realpath(temporary)
  const root = await fs.mkdtemp(path.join(parent, 'raven-runtime-'))

  /** Remove only the unique directory owned by this Electron process. */
  async function dispose() {
    const actual = await fs.realpath(root).catch(error => {
      if (error.code === 'ENOENT') return null
      throw error
    })
    if (actual === null) return
    if (actual !== root || path.dirname(actual) !== parent || !path.basename(actual).startsWith('raven-runtime-')) {
      throw new Error('运行副本路径已变化')
    }
    await fs.rm(actual, { recursive: true, force: true })
  }

  try {
    for (const folder of ['skills', 'tools']) {
      const source = path.join(project, folder)
      await fs.cp(source, path.join(root, folder), {
        recursive: true,
        errorOnExist: true,
        force: false,
        async filter(current) {
          const relative = path.relative(source, current)
          const parts = relative.split(path.sep)
          if (parts.some(part => ['.git', '__pycache__'].includes(part) || part.endsWith('.pyc'))) return false
          if (folder === 'tools' && parts[0] === 'generated') return false
          const info = await fs.lstat(current)
          if (info.isSymbolicLink()) throw new Error('技能和工具运行副本不接受链接或目录联接')
          return info.isFile() || info.isDirectory()
        },
      })
    }
    return { root, dispose }
  } catch (error) {
    await dispose()
    throw error
  }
}

module.exports = { stageRuntimeSources }
