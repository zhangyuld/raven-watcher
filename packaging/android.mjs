/** Build the Android app containing native and WebView workspaces. */
import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { createReadStream } from 'node:fs'
import fs from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../', import.meta.url))
const cache = path.join(root, '.cache/android')
const windows = process.platform === 'win32'
const javaName = windows ? 'java.exe' : 'java'
const gradleVersion = '8.11.1'
const gradleHash = 'f397b287023acdba1e9f6fc5ea72d22dd63669d59ed4a289a29b1a76eee151c6'
const modes = new Set(['--check', '--licenses', '--install-sdk', '--test'])
const args = process.argv.slice(2)
const versionCode = Number(args[0]?.match(/^--version-code=([1-9][0-9]*)$/)?.[1])
const buildRequested = Number.isInteger(versionCode) && versionCode <= 2_100_000_000
if (args.length > 1 || (args.length === 1 && !buildRequested && !modes.has(args[0]))) {
  throw new Error('仅支持 --check / --licenses / --install-sdk / --test，或不带参数构建 APK')
}

/** Check a filesystem candidate without treating missing optional tools as exceptions. @param {string | undefined} value */
async function exists(value) { if (!value) return false; try { await fs.access(value); return true } catch { return false } }

/** Resolve a locally unpacked tool root without scanning unrelated user directories. @param {string} directory @param {string} child */
async function unpacked(directory, child) {
  if (await exists(path.join(directory, child))) return directory
  if (!(await exists(directory))) return undefined
  for (const item of await fs.readdir(directory, { withFileTypes: true })) {
    if (item.isDirectory() && await exists(path.join(directory, item.name, child))) return path.join(directory, item.name)
  }
}

/** Launch a fixed executable with structured arguments and propagate a useful build failure. @param {string} command @param {string[]} parameters @param {NodeJS.ProcessEnv} env */
function run(command, parameters, env) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, parameters, { cwd: root, env, stdio: 'inherit', windowsHide: true })
    child.once('error', reject)
    child.once('exit', code => code === 0 ? resolve(undefined) : reject(new Error(`构建工具退出码 ${code}`)))
  })
}

/** Locate JDK/SDK from explicit environment or the project's private tool cache. */
async function environment() {
  const jdk = process.env.JAVA_HOME || await unpacked(path.join(cache, 'jdk'), `bin/${javaName}`)
  const java = jdk ? path.join(jdk, 'bin', javaName) : javaName
  let sdk = process.env.ANDROID_HOME || process.env.ANDROID_SDK_ROOT
  const local = path.join(root, 'android/local.properties')
  if (!sdk && await exists(local)) {
    const match = (await fs.readFile(local, 'utf8')).match(/^sdk\.dir\s*=\s*(.+)$/m)
    if (match) sdk = match[1].trim().replace(/\\([\\:])/g, '$1')
  }
  sdk ||= path.join(cache, 'sdk')
  const cli = await unpacked(path.join(sdk, 'cmdline-tools'), 'lib/sdkmanager-classpath.jar')
    || await unpacked(path.join(sdk, 'cmdline-tools'), `bin/sdkmanager${windows ? '.bat' : ''}`)
  const env = { ...process.env, ...(jdk ? { JAVA_HOME: jdk } : {}), ANDROID_HOME: sdk, ANDROID_SDK_ROOT: sdk, GRADLE_USER_HOME: path.join(cache, 'gradle-home'), ANDROID_USER_HOME: path.join(cache, 'android-home') }
  return { java, sdk, cli, env }
}

/** Verify the official pinned Gradle archive before unpacking it into the project cache. */
async function gradle() {
  const home = process.env.GRADLE_HOME || path.join(cache, `gradle-${gradleVersion}`)
  const jar = path.join(home, 'lib', `gradle-gradle-cli-main-${gradleVersion}.jar`)
  if (await exists(jar)) return jar
  const archive = path.join(cache, 'downloads', `gradle-${gradleVersion}-bin.zip`)
  await fs.mkdir(path.dirname(archive), { recursive: true })
  if (!(await exists(archive))) {
    console.log(`下载 Gradle ${gradleVersion}（仅首次构建）…`)
    const response = await fetch(`https://services.gradle.org/distributions/gradle-${gradleVersion}-bin.zip`, { signal: AbortSignal.timeout(300000) })
    if (!response.ok) throw new Error(`Gradle 下载失败：HTTP ${response.status}`)
    await fs.writeFile(archive, Buffer.from(await response.arrayBuffer()))
  }
  const hash = createHash('sha256')
  for await (const chunk of createReadStream(archive)) hash.update(chunk)
  if (hash.digest('hex') !== gradleHash) throw new Error(`Gradle 缓存不完整或校验失败，请移走后重试：${archive}`)
  const extract = createRequire(import.meta.url)('extract-zip')
  await extract(archive, { dir: cache })
  if (!(await exists(jar))) throw new Error('Gradle 解压后未找到预期启动器')
  return jar
}

/** Report exact local prerequisites or build a signed debug APK for personal installation. */
async function main() {
  if (args.length === 0) {
    const localPython = path.join(root, windows ? '.venv/Scripts/python.exe' : '.venv/bin/python')
    const python = await exists(localPython) ? localPython : windows ? 'python.exe' : 'python3'
    await run(python, ['-X', 'utf8', path.join(root, 'packaging', 'build-android.py')], process.env)
    return
  }
  const { java, sdk, cli, env } = await environment()
  await fs.mkdir(cache, { recursive: true })
  try { await run(java, ['-version'], env) }
  catch { throw new Error('需要 JDK 17：设置 JAVA_HOME，或解压到 .cache/android/jdk/ 后重试。') }
  if (args[0] === '--test') {
    const classes = path.join(cache, 'java-tests')
    await fs.mkdir(classes, { recursive: true })
    const javac = java === javaName ? windows ? 'javac.exe' : 'javac' : path.join(path.dirname(java), windows ? 'javac.exe' : 'javac')
    await run(javac, ['-encoding', 'UTF-8', '-d', classes, path.join(root, 'android/app/src/main/java/com/ravenwatcher/mobile/ServerAddress.java'), path.join(root, 'android/tests/ServerAddressTest.java')], env)
    await run(java, ['-cp', classes, 'com.ravenwatcher.mobile.ServerAddressTest'], env)
    await run(process.execPath, [path.join(root, 'packaging/test-android-download.cjs')], env)
    return
  }
  const platform = await exists(path.join(sdk, 'platforms/android-35/android.jar'))
  const buildTools = await exists(path.join(sdk, `build-tools/35.0.0/aapt2${windows ? '.exe' : ''}`))
  console.log(`Android SDK: ${sdk}\nAPI 35: ${platform ? '就绪' : '未安装'}\nBuild Tools 35.0.0: ${buildTools ? '就绪' : '未安装'}`)
  if (args[0] === '--check') { if (!platform || !buildTools) process.exitCode = 1; return }
  if (args[0] === '--licenses' || args[0] === '--install-sdk') {
    if (!cli) throw new Error('未找到 Android SDK 命令行工具，请先在 Android Studio 安装 Command-line Tools，或解压到 .cache/android/sdk/cmdline-tools/。')
    await run(java, ['-cp', path.join(cli, 'lib/*'), 'com.android.sdklib.tool.sdkmanager.SdkManagerCli', `--sdk_root=${sdk}`,
      ...(args[0] === '--licenses' ? ['--licenses'] : ['platforms;android-35', 'build-tools;35.0.0', 'platform-tools'])], env)
    if (args[0] === '--install-sdk' && !(await exists(path.join(sdk, 'platforms/android-35/android.jar')) && await exists(path.join(sdk, `build-tools/35.0.0/aapt2${windows ? '.exe' : ''}`))))
      throw new Error('SDK 组件尚未安装；请检查许可是否已确认，以及下载是否成功。')
    return
  }
  if (!platform || !buildTools) throw new Error('缺少 Android SDK 35 / Build Tools 35.0.0。先运行 npm run android:licenses 审阅许可，再运行 npm run android:sdk。')
  const version = JSON.parse(await fs.readFile(path.join(root, 'package.json'), 'utf8')).version
  const drawable = path.join(root, 'android/app/src/main/res/drawable-nodpi')
  const branding = path.join(root, 'frontend/src/assets/branding')
  await fs.mkdir(drawable, { recursive: true })
  await Promise.all([
    fs.copyFile(path.join(branding, 'raven.png'), path.join(drawable, 'raven.png')),
    fs.copyFile(path.join(branding, 'raven-dark.png'), path.join(drawable, 'raven_dark.png')),
  ])
  const keystore = path.join(cache, 'raven-debug.keystore')
  if (!(await exists(keystore))) {
    const keytool = java === javaName ? windows ? 'keytool.exe' : 'keytool' : path.join(path.dirname(java), windows ? 'keytool.exe' : 'keytool')
    await run(keytool, ['-genkeypair', '-noprompt', '-keystore', keystore, '-storepass', 'android', '-keypass', 'android', '-alias', 'androiddebugkey', '-keyalg', 'RSA', '-keysize', '2048', '-validity', '10000', '-dname', 'CN=Raven Watcher Debug,O=Raven Watcher,C=CN'], env)
  }
  await run(java, ['-classpath', await gradle(), 'org.gradle.launcher.GradleMain', '-p', path.join(root, 'android'), '--no-daemon',
    `-PravenVersionCode=${versionCode}`, ':app:assembleDebug', ':app:lintDebug'], env)
  const apkDirectory = path.join(root, 'android/app/build/outputs/apk/debug')
  const metadata = JSON.parse(await fs.readFile(path.join(apkDirectory, 'output-metadata.json'), 'utf8'))
  const apkName = 'app-debug.apk'
  if (!metadata.elements?.some(item => item.outputFile === apkName && item.versionCode === versionCode && item.versionName === version)) {
    throw new Error(`APK 版本与预期不符（versionName ${version}，versionCode ${versionCode}）。`)
  }
  const output = path.join(root, 'release/android', `Raven-Watcher-${version}-native-debug.apk`)
  await fs.mkdir(path.dirname(output), { recursive: true })
  await fs.copyFile(path.join(apkDirectory, apkName), output)
  console.log(`APK 已生成：${output}\n个人安装调试版；更新安装请保留 .cache/android/raven-debug.keystore。`)
}
main().catch(error => { console.error(error.message); process.exitCode = 1 })
