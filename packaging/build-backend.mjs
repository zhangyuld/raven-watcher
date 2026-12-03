/** Build a standalone Python backend plus a separate interpreter for runtime-generated tools. */
import { spawn } from 'node:child_process'
import { cp, mkdir, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../', import.meta.url))
const python = path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
const resources = path.join(root, 'packaging/resources')

/** Execute a Python build command and optionally capture its metadata output. */
async function run(args, capture = false) {
  return new Promise((resolve, reject) => {
    const child = spawn(python, args, { cwd: root, stdio: capture ? ['ignore', 'pipe', 'inherit'] : 'inherit', windowsHide: true })
    let output = ''
    child.stdout?.on('data', chunk => { output += chunk })
    child.once('error', reject)
    child.once('exit', code => code === 0 ? resolve(output.trim()) : reject(new Error(`Python build failed: ${code}`)))
  })
}

await mkdir(resources, { recursive: true })
const frameworkPackages = ['langchain', 'langchain_core', 'langgraph', 'langsmith', 'langchain_text_splitters', 'sqlite_vec', 'jieba', 'pypdf', 'docx', 'python_multipart', 'openpyxl', 'xlrd', 'defusedxml']
const frameworkMetadata = ['langchain', 'langchain-core', 'langgraph', 'langgraph-checkpoint', 'langgraph-prebuilt', 'langgraph-sdk', 'langsmith']
await run(['-m', 'PyInstaller', '--noconfirm', '--clean', '--name', 'agent-backend', '--onedir', '--paths', 'backend', '--add-data', `${path.join(root, 'backend/app/features.json')}${path.delimiter}app`, '--collect-all', 'jsonschema', '--collect-all', 'referencing', '--collect-all', 'rpds', ...frameworkPackages.flatMap(name => ['--collect-all', name]), ...frameworkMetadata.flatMap(name => ['--copy-metadata', name]), '--distpath', resources, '--workpath', 'build/pyinstaller', '--specpath', 'build', 'backend/app/main.py'])
const base = await run(['-c', 'import sys; print(sys.base_prefix)'], true)
await cp(path.join(resources, 'agent-backend'), path.join(resources, 'backend'), { recursive: true })
await run(['-m', 'PyInstaller', '--noconfirm', '--clean', '--name', 'agent-search', '--onedir', '--collect-all', 'ddgs', '--collect-all', 'primp', '--collect-all', 'lxml', '--copy-metadata', 'ddgs', '--distpath', resources, '--workpath', 'build/search-worker', '--specpath', 'build', 'backend/app/modules/web/worker.py'])
await cp(path.join(resources, 'agent-search'), path.join(resources, 'backend/search'), { recursive: true })
await cp(base, path.join(resources, 'python'), { recursive: true, dereference: true, filter: source => !['__pycache__', 'site-packages', 'Scripts'].includes(path.basename(source)) })
// Bundle only the reviewed tool dependency set; generated scripts keep their stdlib runner.
await run(['packaging/stage-tool-deps.py', path.join(resources, 'tool-deps')])
if (process.platform === 'win32') {
  const configuration = path.join(resources, 'python', 'python312._pth')
  await writeFile(configuration, 'python312.zip\n.\nLib\nDLLs\n', 'utf8')
}
await writeFile(path.join(resources, 'build-info.json'), JSON.stringify({ platform: process.platform, arch: process.arch, version: JSON.parse(await readFile(path.join(root, 'package.json'), 'utf8')).version }, null, 2))
