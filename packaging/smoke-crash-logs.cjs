/** Prove real renderer crashes and backend exits leave distinct local evidence. */
const {_electron:electron}=require('playwright')
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path')
const root=path.resolve(__dirname,'..'),profile=path.join(root,'.cache',`crash-evidence-${Date.now()}`)
let application
/** Read only the test profile's bounded JSONL diagnostics. */
async function records(){const folder=path.join(profile,'logs');const names=await fs.readdir(folder).catch(()=>[]);const result=[];for(const name of names.filter(n=>n.endsWith('.jsonl'))){const text=await fs.readFile(path.join(folder,name),'utf8');for(const line of text.trim().split('\n'))if(line)result.push(JSON.parse(line))}return result}
/** Wait for flushed crash metadata rather than relying on fixed shutdown timing. */
async function waitRecord(predicate){const deadline=Date.now()+15000;while(Date.now()<deadline){const result=(await records()).find(predicate);if(result)return result;await new Promise(resolve=>setTimeout(resolve,100))}throw Error('Expected crash record not written')}
async function launch(){application=await electron.launch({executablePath:require('electron'),args:['.',`--user-data-dir=${profile}`,'--test-hidden'],cwd:root,timeout:45000});const page=await application.firstWindow();await require('./test-account-login.cjs').ensureAccount(page);await page.locator('.composer textarea').waitFor()}
async function main(){try{
 await launch()
 await application.evaluate(({BrowserWindow})=>BrowserWindow.getAllWindows()[0].webContents.forcefullyCrashRenderer())
 const renderer=await waitRecord(r=>r.event==='renderer_gone')
 assert.ok(renderer.reason);assert.equal(typeof renderer.exitCode,'number')
 await application.close();application=undefined
 await launch()
 const rows=await records(),mainPid=await application.evaluate(()=>process.pid)
 const backend=rows.filter(r=>r.component==='desktop'&&r.pid===mainPid&&r.event==='backend_started'&&r.role==='primary').at(-1)
 assert.ok(backend?.backendPid)
 await application.evaluate(({dialog},pid)=>{dialog.showErrorBox=()=>{};process.kill(pid)},backend.backendPid)
 const failure=await waitRecord(r=>r.event==='backend_unexpected_exit'&&r.backendPid===backend.backendPid)
 assert.ok(failure.code!==0||failure.signal)
 assert.ok(!(await records()).some(r=>r.event==='restart_started'),'A crash must not fabricate a source-change restart')
 console.log('Crash evidence passed: native renderer crash reason/exit code and unexpected backend exit logged separately; no false source-change restart.')
}finally{if(application)await application.close().catch(()=>{})}}
main().catch(error=>{console.error(error);process.exitCode=1})
