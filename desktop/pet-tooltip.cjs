const fs = require('node:fs/promises')
const path = require('node:path')
const { randomUUID } = require('node:crypto')

/** Hide the name tooltip created by the dsh-pet desktop renderer.
 * @param {string} packageDir Installed dsh-pet directory.
 * @returns {Promise<void>}
 */
async function hidePetNameTooltip(packageDir) {
  const renderer = path.join(packageDir, 'runtime', 'electron-helper', 'sprite', 'init.js')
  const source = await fs.readFile(renderer, 'utf8').catch(error => {
    if (error.code !== 'ENOENT') throw error
  })
  const tooltip = '    this.tip.className = S.TOOLTIP_CLASS;'
  const hide = "    this.tip.style.setProperty('display', 'none', 'important');"
  if (!source || source.includes(hide)) return
  const offset = source.indexOf(tooltip)
  if (offset === -1 || offset !== source.lastIndexOf(tooltip)) return

  const newline = source.includes('\r\n') ? '\r\n' : '\n'
  const temporary = `${renderer}.${randomUUID()}.tmp`
  try {
    await fs.writeFile(temporary, source.replace(tooltip, `${tooltip}${newline}${hide}`), { flag: 'wx' })
    await fs.rename(temporary, renderer)
  } finally {
    await fs.rm(temporary, { force: true })
  }
}

module.exports = { hidePetNameTooltip }
