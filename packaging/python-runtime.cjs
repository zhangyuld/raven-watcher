/** Provision a per-user Python environment using a compatible installed interpreter. */
const { execFile } = require('node:child_process')
const { createHash } = require('node:crypto')
const fs = require('node:fs/promises')
const path = require('node:path')
const { promisify } = require('node:util')
const { preparePortablePython } = require('./python-portable.cjs')

const execute = promisify(execFile)
const versionProbe = 'import sys, struct, sqlite3, ssl, venv, ensurepip; print(sys.executable); raise SystemExit(0 if sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 12) and struct.calcsize("P") == 8 else 1)'
const freezeOnly = /^(altgraph|pefile|pyinstaller(?:-hooks-contrib)?|pywin32-ctypes)==/i
const importProbe = 'import ddgs, fastapi, jieba, langgraph.graph, openpyxl, uvicorn, xlrd, xlwt, olefile, pypdf, sqlite_vec; jieba.get_dict_file().close()'

/** Invoke a process with bounded output. @param {string} executable @param {string[]} args @param {number} [timeout] */
async function run(executable, args, timeout = 10000) {
  const env = { ...process.env, PYTHONUTF8: '1' }
  delete env.PYTHONHOME
  delete env.PYTHONPATH
  return execute(executable, args, { env, windowsHide: true, timeout, encoding: 'utf8', maxBuffer: 4 * 1024 * 1024 })
}

/** Resolve an interpreter through its version probe. @param {string} executable @param {string[]} [prefix] @returns {Promise<string | undefined>} */
async function probe(executable, prefix = []) {
  try {
    const { stdout } = await run(executable, [...prefix, '-I', '-B', '-c', versionProbe])
    const resolved = stdout.trim()
    if (path.isAbsolute(resolved)) return resolved
  } catch { /* A missing executable or an incompatible Python is not usable. */ }
}

/** Find a compatible local Python. @param {string} [selected] @returns {Promise<string | undefined>} */
async function findPython(selected) {
  if (selected) return path.isAbsolute(selected) ? probe(selected) : undefined
  for (const [executable, prefix] of [['py.exe', ['-3.12']], ['python.exe', []], ['python3.exe', []]]) {
    const candidate = await probe(executable, prefix)
    if (candidate) return candidate
  }
  try {
    const { stdout } = await run('uv.exe', ['--no-cache', 'python', 'find', '--system', '3.12'])
    return probe(stdout.trim())
  } catch { /* uv is optional. */ }
}

/** Reuse a ready environment offline or validate a replacement before publishing. @param {{resources: string, directory: string, selected?: string, fetcher?: typeof fetch, onInstall?: () => void}} options @returns {Promise<string>} */
async function preparePython({ resources, directory, selected = process.env.RAVEN_PYTHON_EXE, fetcher, onInstall = () => {} }) {
  const lock = await fs.readFile(path.join(resources, 'backend', 'requirements-lock.txt'), 'utf8')
  const requirements = lock.split(/\r?\n/).filter(line => !freezeOnly.test(line.trim())).join('\n')
  const key = createHash('sha256').update('cpython-3.12-x64\n' + requirements).digest('hex').slice(0, 24)
  const root = path.join(directory, 'python-runtime', key)
  const ready = path.join(root, 'ready.json')
  try {
    const { folder } = JSON.parse(await fs.readFile(ready, 'utf8'))
    if (/^env-[\w-]+$/.test(folder)) {
      const python = path.join(root, folder, 'Scripts', 'python.exe')
      if (await probe(python)) {
        await run(python, ['-I', '-B', '-c', importProbe])
        return python
      }
    }
  } catch { /* A partial or incompatible environment is rebuilt away from the ready one. */ }
  const local = await findPython(selected)
  onInstall()
  const base = local || await preparePortablePython({ directory, probe, fetcher })
  await fs.mkdir(root, { recursive: true })
  const folder = await fs.mkdtemp(path.join(root, 'env-'))
  try {
    await run(base, ['-I', '-B', '-m', 'venv', '--without-pip', folder], 120000)
    const python = path.join(folder, 'Scripts', 'python.exe')
    await run(python, ['-I', '-m', 'ensurepip', '--upgrade'], 120000)
    const manifest = path.join(folder, 'requirements.txt')
    await fs.writeFile(manifest, requirements, { flag: 'wx' })
    await run(python, ['-I', '-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--no-deps', '-r', manifest], 900000)
    await run(python, ['-I', '-m', 'pip', 'check'], 30000)
    await run(python, ['-I', '-B', '-c', importProbe], 30000)
    const pending = path.join(folder, 'ready.json')
    await fs.writeFile(pending, JSON.stringify({ folder: path.basename(folder) }), { flag: 'wx' })
    await fs.rename(pending, ready)
    return python
  } catch (error) {
    // Only the unique directory just created by this attempt is eligible for cleanup.
    const actual = await fs.realpath(folder).catch(() => '')
    if (actual && path.dirname(actual) === await fs.realpath(root) && path.basename(actual).startsWith('env-')) {
      await fs.rm(actual, { recursive: true, force: true }).catch(() => {})
    }
    const reason = String(error.stderr || error.message).split(/\r?\n/).find(line => /^ERROR:/.test(line.trim()))
    throw new Error('Python 依赖初始化失败，请检查网络、pip 源和 Python 安装后重试。' + (reason && !/https?:/i.test(reason) ? '\n' + reason.trim() : ''))
  }
}

module.exports = { preparePython }
