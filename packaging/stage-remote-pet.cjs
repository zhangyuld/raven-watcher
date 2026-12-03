/** Stage the same fixed pet version used by the host for offline client installation. */
const path = require('node:path')
const { cp, mkdir, readFile } = require('node:fs/promises')
const { execFile } = require('node:child_process')
const { promisify } = require('node:util')
const stageRuntime = require('./stage-pet-runtime.cjs')

/** @param {import('electron-builder').BeforePackContext} context */
module.exports = async function stageRemotePet(context) {
  await stageRuntime(context)
  const target = path.join(context.packager.projectDir, 'packaging', 'resources', 'pet-package')
  await mkdir(target, { recursive: true })
  const source = process.env.RAVEN_PET_PACKAGE_DIR
  if (source) {
    const manifest = JSON.parse(await readFile(path.join(source, 'dsh-pet', 'package.json'), 'utf8'))
    if (manifest.name !== 'dsh-pet' || manifest.version !== '0.4.7') throw new Error('离线桌宠目录必须包含 dsh-pet 0.4.7')
    await cp(source, path.join(target, 'node_modules'), { recursive: true, dereference: true })
    return
  }
  await promisify(execFile)(process.execPath, [
    process.env.npm_execpath, 'install', 'dsh-pet@0.4.7', '--prefix', target, '--save-exact',
    '--omit=dev', '--ignore-scripts', '--legacy-peer-deps', '--no-audit', '--no-fund',
    '--fetch-retries=0', '--fetch-timeout=30000',
  ], { windowsHide: true, timeout: 180000 })
}
