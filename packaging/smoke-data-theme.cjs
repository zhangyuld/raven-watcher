/** Actual password UI, cross-profile safeStorage migration and live theme persistence. */
const { _electron: electron } = require('playwright')
const { DatabaseSync } = require('node:sqlite')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const root = path.resolve(__dirname,'..')
let application
/** Wait on fixture state without returning credential material. */
async function until(check) { for (let i=0;i<150;i++) { if(await check()) return; await new Promise(resolve=>setTimeout(resolve,100)) } throw new Error('fixture timed out') }
/** Launch a synthetic profile; no default AppData directory is used. */
async function launch(args) { return electron.launch({executablePath:require('electron'),args,cwd:root,timeout:45000}) }
/** Prepare a small business database and a nested attachment. */
async function profile(directory, label) {
  await fs.mkdir(directory,{recursive:true})
  const db = new DatabaseSync(path.join(directory,'raven-watcher.sqlite3'))
  db.exec('PRAGMA user_version=0; CREATE TABLE documents(id TEXT PRIMARY KEY,value TEXT);')
  db.prepare('INSERT INTO documents VALUES (?,?)').run('settings',JSON.stringify({theme:'dark',connections:[{id:'default',name:'fixture',base_url:'https://unit.invalid/v1',model:'test',timeout:120}],active_connection_id:'default'}))
  db.prepare('INSERT INTO documents VALUES (?,?)').run('fixture',JSON.stringify(label));db.close()
  await fs.mkdir(path.join(directory,'memory'),{recursive:true});await fs.writeFile(path.join(directory,'memory',label),label)
}
/** Verify both desktop features with synthetic data only. */
async function main() {
  const temporary=await fs.mkdtemp(path.join(root,'.cache','data-ui-'))
  try {
    const source=path.join(temporary,'source'),target=path.join(temporary,'target'),resources=path.join(temporary,'resources')
    await profile(source,'seed');await profile(target,'old')
    await fs.mkdir(path.join(resources,'migration'),{recursive:true})
    await new Promise((resolve,reject)=>{ const env={...process.env};delete env.ELECTRON_RUN_AS_NODE;const child=spawn(require('electron'),['packaging/data-ui-fixture.cjs',`--user-data-dir=${source}`,'--initialize'],{cwd:root,env,windowsHide:true,stdio:'ignore'});child.on('error',reject);child.on('exit',code=>code===0 ? resolve() : reject(new Error('fixture init failed'))) })
    const file=path.join(resources,'migration/seed.raven')
    application=await launch(['packaging/export-personal-data.cjs',`--source-data=${source}`,`--output-data=${file}`])
    const prompt=await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(prompt);await prompt.locator('#password').fill('synthetic-password-123');await prompt.locator('#repeat').fill('synthetic-password-123')
    const exported = application.waitForEvent('close')
    await prompt.getByRole('button',{name:'确认',exact:true}).click()
    await exported
    assert.ok((await fs.stat(file)).size > 32);await application.close().catch(()=>{})
    application=await launch(['packaging/data-ui-fixture.cjs',`--user-data-dir=${target}`,`--fixture-resources=${resources}`])
    await until(()=>application.evaluate(()=>!!globalThis.fixture))
    const dialog=application.waitForEvent('window')
    await application.evaluate(()=>{void globalThis.beginImport(false)})
    const passwordWindow=await dialog
    assert.equal(await passwordWindow.locator('#confirmation').isVisible(),false)
    await passwordWindow.locator('#password').fill('synthetic-password-123');await passwordWindow.getByRole('button',{name:'确认',exact:true}).click()
    await until(()=>application.evaluate(()=>globalThis.fixture.result !== null))
    assert.equal(await application.evaluate(()=>globalThis.fixture.result),'done')
    assert.equal(await application.evaluate(()=>globalThis.verifyKey()),true)
    assert.equal(await fs.stat(path.join(target,'memory/old')).catch(()=>null),null)
    assert.equal(await fs.readFile(path.join(target,'memory/seed'),'utf8'),'seed')
    const backups=(await fs.readdir(target)).filter(name=>name.startsWith('.migration-backup-'))
    assert.equal(backups.length,1);assert.equal(await fs.readFile(path.join(target,backups[0],'memory/old'),'utf8'),'old')
    const count=await application.evaluate(()=>globalThis.fixture.dialogs)
    await application.evaluate(()=>{void globalThis.beginImport(false)})
    await until(()=>application.evaluate(()=>globalThis.fixture.result !== null))
    assert.equal(await application.evaluate(()=>globalThis.fixture.dialogs),count)
    await application.evaluate(()=>{globalThis.fixture.choice=1;void globalThis.beginImport(true)})
    await until(()=>application.evaluate(()=>globalThis.fixture.result !== null))
    assert.equal(JSON.parse(await fs.readFile(path.join(target,'.data-import-state.json'))).decision,'kept')
    await application.close();application=null
    // Start the real application on the imported fixture; theme must survive database initialization.
    application=await launch(['.',`--user-data-dir=${target}`,'--test-hidden'])
    const page=await application.firstWindow(); await require('./test-account-login.cjs').ensureAccount(page);await page.locator('.composer textarea').waitFor()
    await page.waitForFunction(()=>document.documentElement.classList.contains('dark'))
    await page.getByRole('button',{name:'设置',exact:true}).click()
    await page.getByRole('tab',{name:'通用设置',exact:true}).click()
    await page.getByText('浅色',{exact:true}).click()
    await page.waitForFunction(()=>!document.documentElement.classList.contains('dark'))
    await page.waitForFunction(async()=>{ const r=await window.desktop.getRuntime();return (await (await fetch(r.baseUrl+'/settings',{headers:{Authorization:'Bearer '+r.token}})).json()).theme==='light' })
    await page.reload();await page.getByRole('radio',{name:'深色',exact:true}).waitFor()
    assert.equal(await page.evaluate(()=>document.documentElement.classList.contains('dark')),false)
    await page.getByText('深色',{exact:true}).click();await page.waitForFunction(()=>document.documentElement.classList.contains('dark'))
    await page.getByRole('tab',{name:'知识图谱',exact:true}).click()
    await page.locator('.graph-view').getByRole('button',{name:'全屏',exact:true}).click()
    assert.equal(await page.locator('.graph-fullscreen').evaluate(element=>getComputedStyle(element).backgroundColor),'rgb(27, 27, 27)')
    await page.screenshot({path:path.join(root,'.cache/theme-dark-graph.png')})
    await page.keyboard.press('Escape')
    await application.close();application=null
    console.log('Data/theme desktop passed: password UI, encrypted export, target safeStorage rekey, replace/backup/remember/keep, real startup, theme save/reload and dark fullscreen graph.')
  } finally { if(application) await application.close(); const resolved=await fs.realpath(temporary);assert.equal(path.dirname(resolved),await fs.realpath(path.join(root,'.cache')));await fs.rm(resolved,{recursive:true,force:true}) }
}
main().catch(error=>{console.error(error);process.exitCode=1})
