/** Stage the build machine's Node and npm for desktop pet installation on clean Windows systems. */
const fs = require('node:fs/promises')
const path = require('node:path')

/** @param {import('electron-builder').BeforePackContext} context */
module.exports = async function stagePetRuntime(context) {
  if (context.electronPlatformName !== 'win32') return
  if (process.platform !== 'win32' || process.arch !== 'x64') throw new Error('桌宠运行时需要 Windows x64 Node.js 构建环境')
  const target = path.join(context.packager.projectDir, 'packaging', 'resources', 'pet-node')
  const npm = process.env.npm_execpath || path.join(path.dirname(process.execPath), 'node_modules', 'npm', 'bin', 'npm-cli.js')
  const npmRoot = path.dirname(path.dirname(await fs.realpath(npm)))
  const manifest = JSON.parse(await fs.readFile(path.join(npmRoot, 'package.json'), 'utf8'))
  if (manifest.name !== 'npm') throw new Error('桌宠运行时打包需要 npm')
  await fs.mkdir(target, { recursive: true })
  await fs.copyFile(process.execPath, path.join(target, 'node.exe'))
  await fs.cp(npmRoot, path.join(target, 'npm'), { recursive: true, dereference: true })
}
