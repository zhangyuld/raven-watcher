/** Content watching regressions use only a disposable project fixture. */
import { mkdtemp, mkdir, writeFile, utimes, rm } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import assert from 'node:assert/strict'
import { watchSources, isRestartSource } from './source-watcher.mjs'
const root = await mkdtemp(path.join(os.tmpdir(), 'raven-watch-'))
let watcher
const changes=[], errors=[]
const pause=()=>new Promise(resolve=>setTimeout(resolve,220))
try {
 for(const folder of ['desktop','backend/app','tools/generated','tools/__pycache__'])await mkdir(path.join(root,folder),{recursive:true})
 const source=path.join(root,'backend/app/main.py')
 await writeFile(source,'a=1\n')
 watcher=await watchSources({root,delay:45,onChanges:batch=>changes.push(batch.map(({path,type})=>({path,type}))),onError:e=>errors.push(e)})
 await writeFile(source,'a=1\n');await utimes(source,new Date(),new Date());await pause()
 assert.equal(changes.length,0,'identical bytes/timestamp changes must not restart')
 await writeFile(path.join(root,'tools/generated/job.py'),'x=1');await writeFile(path.join(root,'tools/state.json'),'{}');await pause()
 assert.equal(changes.length,0,'runtime artifacts must not restart')
 await writeFile(source,'a=2\n');await writeFile(source,'a=3\n');await pause()
 assert.deepEqual(changes.shift(),[{path:'backend/app/main.py',type:'changed'}])
 await writeFile(path.join(root,'desktop/new.cjs'),'module.exports=1');await pause()
 assert.deepEqual(changes.shift(),[{path:'desktop/new.cjs',type:'added'}])
 await rm(path.join(root,'desktop/new.cjs'));await pause()
 assert.deepEqual(changes.shift(),[{path:'desktop/new.cjs',type:'deleted'}])
 await writeFile(path.join(root,'tools/tools.json'),'[]');await pause()
 assert.deepEqual(changes.shift(),[{path:'tools/tools.json',type:'added'}])
 assert.ok(isRestartSource('backend/app/features.json'));assert.ok(!isRestartSource('tools/__pycache__/anything.py'))
 assert.deepEqual(errors,[]);assert.equal(changes.length,0)
 console.log('Source watcher: identical writes/timestamps ignored; runtime artifacts excluded; real edit/add/delete/manifest changes detected once.')
}finally{watcher?.close();await rm(root,{recursive:true,force:true})}
