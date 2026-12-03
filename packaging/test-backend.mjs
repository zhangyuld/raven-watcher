/** Run backend integration tests with the project interpreter on the current platform. */
import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const root = fileURLToPath(new URL('../', import.meta.url))
const python = path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
const child = spawn(python, ['-m', 'unittest', 'discover', '-s', 'tests', '-v'], { cwd: path.join(root, 'backend'), stdio: 'inherit', windowsHide: true })
child.once('error', error => { console.error(error.message); process.exitCode = 1 })
child.once('exit', code => { process.exitCode = code ?? 1 })
