/** Local bounded diagnostics shared by Electron and its development supervisor. */
const fs = require('node:fs')
const path = require('node:path')
const readline = require('node:readline')

/** Redact common credential forms before any diagnostic text reaches disk. @param {string} value */
function redact(value) {
  return String(value).replace(/(https?:\/\/)[^/\s:@]+:[^/@\s]+@/gi, '$1[redacted]@').replace(/Bearer\s+[^\s"',}]+/gi, 'Bearer [redacted]')
    .replace(/((?:api[_-]?key|password|authorization|access[_-]?token|AGENT_SESSION_TOKEN|secret)["']?\s*[:=]\s*["']?)[^\s"',}]+/gi, '$1[redacted]')
    .replace(/\bsk-[a-zA-Z0-9_-]{8,}/g, '[redacted]').slice(0, 16000)
}
/** @param {{directory:string,component:string,now?:()=>number,maxBytes?:number}} options */
function createDiagnostics({ directory, component, now = Date.now, maxBytes = 2 * 1024 * 1024 }) {
  const folder = path.resolve(directory, 'logs'), prefix = `${component}-${process.pid}-`
  let segment = 0, day = ''
  /** Keep today and the preceding six UTC dates, never retaining more than seven days. */
  function cleanup() {
    try {
      fs.mkdirSync(folder, { recursive: true })
      const cutoff = new Date(now() - 6 * 86400000).toISOString().slice(0, 10)
      for (const entry of fs.readdirSync(folder, { withFileTypes: true })) {
        const match = /^(?:desktop|development|backend)-.*?(\d{4}-\d{2}-\d{2})-\d+\.(?:jsonl|log)$/.exec(entry.name)
        if (entry.isFile() && match && match[1] < cutoff) fs.unlinkSync(path.join(folder, entry.name))
      }
    } catch { /* Diagnostics must not take the application down when storage is unavailable. */ }
  }
  /** Append one structured event; use four bounded segments per process and date. @param {string} event @param {object} [details] */
  function write(event, details = {}) {
    try {
      const stamp = new Date(now()).toISOString(), current = stamp.slice(0, 10)
      if (current !== day) { day = current; segment = 0; cleanup() }
      const line = JSON.stringify({ time: stamp, component, pid: process.pid, event, ...details }, (key, value) => {
        if (/(?:password|secret|api[_-]?key|authorization|token)/i.test(key)) return '[redacted]'
        if (value instanceof Error) return { name: value.name, message: value.message, stack: value.stack }
        return typeof value === 'string' ? redact(value) : value
      }) + '\n'
      let file = path.join(folder, `${prefix}${day}-${segment}.jsonl`)
      if (fs.existsSync(file) && fs.statSync(file).size + Buffer.byteLength(line) > maxBytes) { segment = (segment + 1) % 4; file = path.join(folder, `${prefix}${day}-${segment}.jsonl`); fs.writeFileSync(file, '') }
      fs.appendFileSync(file, line, 'utf8')
    } catch { /* Preserve the original failure when diagnostic writing itself fails. */ }
  }
  /** Preserve backend tracebacks while omitting raw provider payloads and response bodies. @param {import('node:child_process').ChildProcess} child @param {object} [context] */
  function attach(child, context = {}) {
    write('backend_started', { ...context, backendPid: child.pid })
    const lines = readline.createInterface({ input: child.stderr })
    let count = 0, windowStart = now()
    lines.on('line', line => {
      if (now() - windowStart > 60000) { count = 0; windowStart = now() }
      if (++count > 200) return
      // Python stack frames and exception names are useful; source lines can contain user literals.
      if (/^\s*File ".*", line \d+|^Traceback|^[A-Za-z_][\w.]*?(?:Error|Exception):|^Fatal Python error|^Current thread|^Thread 0x/.test(line)) write('backend_stderr', { ...context, backendPid: child.pid, text: /^\w.*(?:Error|Exception):/.test(line) ? line.split(':')[0] : line })
    })
    child.on('error', error => write('backend_process_error', { ...context, backendPid: child.pid, error }))
    child.on('exit', (code, signal) => { write('backend_exit', { ...context, backendPid: child.pid, code, signal }); lines.close() })
  }
  cleanup()
  const timer = setInterval(cleanup, 3600000); timer.unref()
  return { write, attach, cleanup, folder, close: () => clearInterval(timer) }
}
module.exports = { createDiagnostics, redact }
