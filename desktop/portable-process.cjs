/** Fixed private Python migration command, separate from the owned HTTP backend. */
const { spawn } = require('node:child_process')
const path = require('node:path')
/** Invoke only the migration protocol; never echo process input or stderr containing data. @param {string} root @param {boolean} packaged @param {Record<string,unknown>} value @returns {Promise<{ok:true} & Record<string,unknown>>} */
function portableProcess(root, packaged, value) {
  const executable = packaged ? path.join(root,'backend','agent-backend.exe') : path.join(root,'.venv','Scripts','python.exe')
  const args = packaged ? ['--portable-data'] : ['-m','app.infrastructure.portable_data']
  return new Promise((resolve,reject) => {
    const child = spawn(executable,args,{ cwd: packaged ? root : path.join(root,'backend'), env: {...process.env, PYTHONUTF8:'1', PYTHONUNBUFFERED:'1'}, windowsHide: true, stdio: ['pipe','pipe','pipe'] })
    let output = ''
    const timer = setTimeout(() => { child.kill(); reject(new Error('迁移资料处理超时，原始数据已保留')) },300000)
    child.stderr.resume()
    child.stdin.on('error',()=>{})
    child.stdout.setEncoding('utf8'); child.stdout.on('data', text => { output += text; if (output.length > 2 * 1024 * 1024) child.kill() })
    child.on('error',()=>{ clearTimeout(timer); reject(new Error('迁移处理程序无法启动')) })
    child.on('close',code => { clearTimeout(timer); try { const result = JSON.parse(output); if (code || !result.ok) throw new Error(); resolve(result) } catch { reject(new Error('迁移资料检查失败，请检查文件、版本、链接和大小限制')) } })
    child.stdin.end(JSON.stringify(value))
  })
}
module.exports = { portableProcess }
