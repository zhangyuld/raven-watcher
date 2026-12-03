/** Prepare the Windows runtime and the approved project tools for the installer. */
const fs = require('node:fs/promises')
const path = require('node:path')
const stagePetRuntime = require('./stage-pet-runtime.cjs')

/** @param {import('electron-builder').BeforePackContext} context */
module.exports = async function stageDesktopResources(context) {
  await stagePetRuntime(context)
  const root = context.packager.projectDir
  const source = path.join(root, 'tools', 'generated')
  const target = path.join(root, 'packaging', 'resources', 'generated-tools')
  await fs.rm(target, { recursive: true, force: true })
  await fs.mkdir(target, { recursive: true })
  const folders = await fs.readdir(source, { withFileTypes: true }).catch(error => {
    if (error.code === 'ENOENT') return []
    throw error
  })
  for (const folder of folders) {
    if (!folder.isDirectory() || !/^[a-z][a-z0-9_]{0,79}$/.test(folder.name)) continue
    const directory = path.join(source, folder.name)
    const manifestPath = path.join(directory, 'manifest.json')
    const manifestStat = await fs.lstat(manifestPath).catch(error => {
      if (error.code === 'ENOENT') return null
      throw error
    })
    if (!manifestStat?.isFile()) continue
    const manifest = JSON.parse(await fs.readFile(manifestPath, 'utf8'))
    if (manifest.enabled !== true) continue
    if (manifest.name !== folder.name || !/^[a-f0-9]{12}$/.test(manifest.version)) {
      throw new Error(`生成工具的名称或版本无效：${folder.name}`)
    }
    const output = path.join(target, folder.name)
    await fs.mkdir(output)
    if (manifest.kind !== 'workflow') {
      const script = `${manifest.version}.py`
      const scriptPath = path.join(directory, script)
      if (!(await fs.lstat(scriptPath)).isFile()) throw new Error(`生成工具的入口无效：${folder.name}`)
      await fs.copyFile(scriptPath, path.join(output, script))
    }
    await fs.writeFile(path.join(output, 'manifest.json'), JSON.stringify(manifest))
  }
}
