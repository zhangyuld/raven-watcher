/** Deterministic browser gateway verification with no real profile or provider credentials. */
const assert=require('node:assert/strict')
const {createServer}=require('node:http')
const {EventEmitter}=require('node:events')
const fs=require('node:fs/promises')
const path=require('node:path')
const fetch=(url,options={})=>globalThis.fetch(url,{...options,headers:{...options.headers,Connection:'close'}})
const {createRemoteGateway,revision}=require('../desktop/remote-gateway.cjs')
const {createClientDownloads}=require('../desktop/client-downloads.cjs')
const {createTaskNotifier}=require('../desktop/task-notifier.cjs')
const {createWorkspaceHandler,probeGateway,apiVersion}=require('../desktop/remote-client/local-workspace.cjs')
/** Exercise authentication, capability boundaries and cross-device stale-edit protection. */
async function main(){
 const directory=await fs.mkdtemp(path.join(__dirname,'../.cache/remote-test-'))
 let settings={theme:'light',welcome_message:'hello',normalize_input:true,tools_enabled:true,discussion:{},personas:[],default_persona_id:'one',connections:[],active_connection_id:'one',web:{engine:'auto'}}
 let cancel=0,releaseObserver
 let noticeSubmit
 const internal=createServer(async(req,res)=>{
  assert.equal(req.headers.authorization,'Bearer private-internal-token')
  assert.equal(req.headers['x-raven-upstream-remote'],'1')
  res.setHeader('Content-Type','application/json')
  if(req.url==='/settings'){
   if(req.method==='PUT'){let text='';for await(const chunk of req)text+=chunk;settings={...settings,...JSON.parse(text)}}
   res.end(JSON.stringify(settings));return
  }
  if(req.url==='/runs/run/observe'){res.setHeader('Content-Type','text/event-stream');res.write('data: {"type":"text","text":"one"}\n\n');releaseObserver=()=>res.end('data: {"type":"done","status":"completed"}\n\n');return}
  if(req.url.startsWith('/runs/run/poll')) {res.end(JSON.stringify({cursor:4,changed:true,terminal:true,run:{id:'run',status:'completed'},messages:[{id:'answer',content:'JSON output'}]}));return}
  if(req.url==='/runs/run/cancel')cancel++
  if(req.url==='/chat/submit') noticeSubmit=req.headers['x-raven-upstream-notice']
  res.end(JSON.stringify({saved:true}))
 })
 await new Promise(resolve=>internal.listen(0,'127.0.0.1',resolve))
 const privateUrl=`http://127.0.0.1:${internal.address().port}`
 const getSettings=async()=>settings
 const downloads=createClientDownloads(directory)
 const makeGateway=()=>createRemoteGateway({directory,frontend:path.join(__dirname,'../frontend/dist'),request:getSettings,runtime:()=>({baseUrl:privateUrl,token:'private-internal-token',version:'0.8.0'}),commands:{saveConnection:async()=>({saved:true})},downloads})
 let gateway=makeGateway()
 const probe=createServer();await new Promise(resolve=>probe.listen(0,'127.0.0.1',resolve));const port=probe.address().port;await new Promise(resolve=>probe.close(resolve))
 const base=`http://127.0.0.1:${port}`
 try{
  await gateway.start();assert.equal(gateway.status().enabled,false)
  for(const password of ['12345','1234567890123']) await assert.rejects(gateway.configure({enabled:true,port,password}), /6–12/)
  await gateway.configure({enabled:true,port,password:'123456'})
  const installer=path.join(directory,'Raven-Setup.exe')
  const data=Buffer.from('MZtest-installer')
  await fs.writeFile(installer,data)
  const migration=path.join(directory,'Raven-WithData-Setup.exe')
  await fs.writeFile(migration,data)
  const description={title:'远程桌面',platform:'windows-remote',version:'0.9.0',notes:'示例发布说明'}
  await assert.rejects(downloads.save({...description,platform:''},installer),/平台/)
  await assert.rejects(downloads.save(description,migration),/迁移包/)
  const draft=(await downloads.save(description,installer)).releases[0]
  const readPublic=async()=>await (await fetch(base+'/downloads/index.json')).json()
  assert.deepEqual(await readPublic(),[])
  await downloads.change(draft.id,'publish')
  const [entry]=await readPublic(), link=base+entry.downloadPath
  assert.equal(entry.title,description.title);assert.equal(entry.notes,description.notes)
  assert.equal(entry.sha256,require('node:crypto').createHash('sha256').update(data).digest('hex'))
  const full=await fetch(link,{headers:{'Sec-Fetch-Site':'cross-site'}})
  assert.deepEqual(Buffer.from(await full.arrayBuffer()),data)
  assert.match(full.headers.get('content-disposition'),/^attachment;/)
  const partial=await fetch(link,{headers:{Range:'bytes=2-5'}})
  assert.equal(partial.status,206)
  assert.deepEqual(Buffer.from(await partial.arrayBuffer()),data.subarray(2,6))
  assert.equal((await fetch(link,{method:'HEAD'})).headers.get('content-length'),String(data.length))
  assert.equal((await fetch(link,{method:'POST'})).status,405)
  await fs.writeFile(installer,Buffer.from('MZupdated-installer'))
  await downloads.save({...description,id:draft.id,version:'0.9.1'},installer)
  assert.equal((await readPublic())[0].version,'0.9.0')
  assert.deepEqual(Buffer.from(await (await fetch(link)).arrayBuffer()),data)
  await downloads.change(draft.id,'publish')
  const [updated]=await readPublic()
  assert.equal(updated.version,'0.9.1')
  assert.equal((await fetch(link)).status,404)
  const showcaseInstaller=path.join(directory,'Raven-Preview-Setup.exe')
  const showcaseData=Buffer.from('MZprivate-showcase-installer')
  await fs.writeFile(showcaseInstaller,showcaseData)
  const showcaseDescription={...description,id:draft.id,version:'',visibility:'showcase'}
  await assert.rejects(downloads.save(showcaseDescription,migration),/迁移包/)
  const showcaseDraft=(await downloads.save(showcaseDescription,showcaseInstaller)).releases[0]
  assert.equal(showcaseDraft.draft.artifact.name,'Raven-Preview-Setup.exe')
  const privatePath=`/downloads/files/${draft.id}/${showcaseDraft.draft.artifact.id}`
  assert.equal((await fetch(base+privatePath)).status,404)
  assert.equal((await readPublic())[0].downloadPath,updated.downloadPath)
  await downloads.change(draft.id,'publish')
  const [showcase]=await readPublic()
  assert.deepEqual(showcase,{
   id:draft.id,title:description.title,platform:description.platform,version:'',
   notes:description.notes,publishedAt:showcase.publishedAt,visibility:'showcase'
  })
  assert.equal((await fetch(base+updated.downloadPath)).status,404)
  assert.equal((await fetch(base+updated.downloadPath,{method:'HEAD'})).status,404)
  assert.equal((await fetch(base+privatePath)).status,404)
  assert.equal((await fetch(base+privatePath,{method:'HEAD'})).status,404)
  await downloads.save({...showcaseDescription,visibility:'download'})
  assert.equal((await fetch(base+privatePath)).status,404)
  await downloads.change(draft.id,'publish')
  assert.equal((await readPublic())[0].downloadPath,privatePath)
  assert.deepEqual(Buffer.from(await (await fetch(base+privatePath)).arrayBuffer()),showcaseData)
  await downloads.change(draft.id,'unpublish')
  assert.deepEqual(await readPublic(),[])
  const fileless=(await downloads.save({title:'移动端功能展示',platform:'android',visibility:'showcase'})).releases[0]
  assert.equal(fileless.draft.artifact,null)
  await downloads.change(fileless.id,'publish')
  assert.equal((await readPublic())[0].visibility,'showcase')
  const page=await fetch(base+'/download',{headers:{'Sec-Fetch-Site':'cross-site'}})
  assert.equal(page.status,200)
  assert.match(page.headers.get('content-type'),/^text\/html/)
  const disk=await fs.readFile(path.join(directory,'remote-access.json'),'utf8');assert.ok(!disk.includes('123456'))
  assert.equal((await fetch(base+'/api/settings')).status,401)
  assert.equal((await fetch(base+'/remote/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:'wrong'})})).status,401)
  const login=await fetch(base+'/remote/login',{method:'POST',headers:{'Content-Type':'application/json','X-Forwarded-Proto':'https'},body:JSON.stringify({password:'123456'})})
  assert.equal(login.status,200);assert.ok(login.headers.get('set-cookie').includes('HttpOnly'));assert.ok(login.headers.get('set-cookie').includes('Secure'))
  assert.ok(login.headers.get('set-cookie').includes('Max-Age=86400'))
  const cookie=login.headers.get('set-cookie').split(';')[0]
  const session=await(await fetch(base+'/remote/session',{headers:{cookie}})).json();assert.equal(session.token,'');assert.equal(session.baseUrl,'/api')
  const headers={cookie,'Content-Type':'application/json','X-Raven-CSRF':session.csrf}
  const persisted=await fs.readFile(path.join(directory,'remote-sessions.json'),'utf8')
  assert.ok(!persisted.includes(cookie.split('=')[1]),'Do not persist raw cookie tokens')
  await gateway.close();gateway=makeGateway();await gateway.start()
  const restored=await fetch(base+'/remote/session',{headers:{cookie}})
  assert.equal(restored.status,200,'Restart must retain an unexpired session')
  assert.equal((await restored.json()).csrf,session.csrf,'CSRF must survive the same restart')
  await gateway.configure({enabled:true,port})
  assert.equal((await fetch(base+'/remote/session',{headers:{cookie}})).status,200,'Saving without a password change preserves login')
  for(const route of ['/api/session/credentials','/api/cognition/memories','/api/cognition/graph','/api/knowledge/documents','/api/notifications'])assert.equal((await fetch(base+route,{headers})).status,403)
  assert.equal((await fetch(base+'/remote/rpc',{method:'POST',headers,body:JSON.stringify({command:'openDataFolder'})})).status,403)
  assert.equal((await fetch(base+'/remote/rpc',{method:'POST',headers,body:JSON.stringify({command:'constructor'})})).status,403)
  assert.equal((await fetch(base+'/api/settings',{method:'PUT',headers:{cookie,'Content-Type':'application/json'},body:'{}'})).status,403)
  const saved=await fetch(base+'/api/settings',{headers});assert.equal(saved.status,200)
  const versions=JSON.parse(saved.headers.get('x-raven-revisions'));assert.equal(versions.general,revision(settings,'general'))
  settings.welcome_message='changed-on-desktop'
  assert.equal((await fetch(base+'/api/settings',{method:'PUT',headers:{...headers,'X-Raven-Revision':versions.general},body:JSON.stringify({welcome_message:'stale'})})).status,409)
  assert.equal((await fetch(base+'/api/settings?ignored=yes',{method:'PUT',headers:{...headers,'X-Raven-Revision':versions.general},body:'{}'})).status,409)
  const fresh=await fetch(base+'/api/settings',{headers});const rev=JSON.parse(fresh.headers.get('x-raven-revisions')).general
  assert.equal((await fetch(base+'/api/settings',{method:'PUT',headers:{...headers,'X-Raven-Revision':rev},body:JSON.stringify({welcome_message:'phone'})})).status,200);assert.equal(settings.welcome_message,'phone')
  assert.equal((await fetch(base+'/api/settings',{headers:{...headers,origin:'https://evil.invalid'}})).status,403)
  const stream=await fetch(base+'/api/runs/run/observe',{headers,signal:AbortSignal.timeout(10000)});assert.ok(stream.headers.get('content-type').includes('text/event-stream'));assert.equal(stream.headers.get('x-accel-buffering'),'no')
  const streamReader=stream.body.getReader(),first=await streamReader.read();assert.ok(new TextDecoder().decode(first.value).includes('"text":"one"'),'Gateway must forward output before the source completes');releaseObserver()
  let tail='';while(true){const chunk=await streamReader.read();if(chunk.done)break;tail+=new TextDecoder().decode(chunk.value)}streamReader.releaseLock();assert.ok(tail.includes('"type":"done"'));assert.equal(cancel,0)
  const poll=await fetch(base+'/api/runs/run/poll?after=0&wait=12',{headers});assert.equal(poll.status,200);assert.equal((await poll.json()).messages[0].content,'JSON output');assert.ok(poll.headers.get('content-type').includes('application/json'))
  assert.equal((await fetch(base+'/')).status,200)
  await gateway.configure({enabled:true,port,password:'AbC!23xyz789'})
  assert.equal((await fetch(base+'/remote/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:'AbC!23xyz789'})})).status,200)
  assert.equal((await fetch(base+'/remote/session',{headers:{cookie}})).status,401)
  for(const password of ['abcdef','ABCDEF','!@#$%^']) {
    await gateway.configure({enabled:true,port,password})
    const result=await fetch(base+'/remote/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password})})
    assert.equal(result.status,200,'Single character category passwords must be accepted')
  }
  const logoutLogin=await fetch(base+'/remote/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:'!@#$%^'})})
  const logoutCookie=logoutLogin.headers.get('set-cookie').split(';')[0]
  const logoutSession=await(await fetch(base+'/remote/session',{headers:{cookie:logoutCookie}})).json()
  assert.equal((await fetch(base+'/remote/logout',{method:'POST',headers:{cookie:logoutCookie,'X-Raven-CSRF':logoutSession.csrf}})).status,200)
  await gateway.close();gateway=makeGateway();await gateway.start()
  assert.equal((await fetch(base+'/remote/session',{headers:{cookie:logoutCookie}})).status,401,'Logout cannot be undone by a restart')
  // Restore a synthetic pre-upgrade hash; no password migration or plaintext storage is needed.
  await gateway.close()
  const {randomBytes,scryptSync}=require('node:crypto'),salt=randomBytes(16).toString('hex'),legacy='legacy-long-password-123'
  await fs.writeFile(path.join(directory,'remote-access.json'),JSON.stringify({enabled:true,port,salt,hash:scryptSync(legacy,salt,32).toString('hex')}))
  await gateway.start()
  const legacyLogin=await fetch(base+'/remote/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:legacy})})
  assert.equal(legacyLogin.status,200,'Existing long passwords must survive restart')
  await gateway.configure({enabled:true,port,password:'123456'})
  const legacyCookie=legacyLogin.headers.get('set-cookie').split(';')[0]
  await gateway.close();gateway=makeGateway();await gateway.start()
  assert.equal((await fetch(base+'/remote/session',{headers:{cookie:legacyCookie}})).status,401,'Password change revocation must survive restart')
  assert.equal((await fetch(base+'/remote/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:legacy})})).status,401)
  const beforeDisable=await fetch(base+'/remote/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:'123456'})})
  const disabledCookie=beforeDisable.headers.get('set-cookie').split(';')[0]
  await gateway.configure({enabled:false,port});assert.equal(gateway.status().running,false)
  await gateway.close();gateway=makeGateway();await gateway.start()
  await gateway.configure({enabled:true,port})
  assert.equal((await fetch(base+'/remote/session',{headers:{cookie:disabledCookie}})).status,401,'Disabling access revokes saved sessions')
  await gateway.close()
  const resolveAccount=async id=>{
    assert.equal(id,'desktop-user')
    return { request:getSettings, runtime:()=>({baseUrl:privateUrl,token:'private-internal-token',version:'0.9.0'}) }
  }
  const accounts={
    binding:()=> 'account-bound-test', ready:()=>true,
    authenticate:()=>({id:'desktop-user',revision:'current'}),
    valid:session=>session.accountId==='desktop-user'&&session.accountRevision==='current',
    public:()=>({id:'desktop-user',admin:false}),
  }
  gateway=createRemoteGateway({directory,frontend:path.join(__dirname,'../frontend/dist'),accounts,resolveAccount})
  await gateway.start()
  const desktopLogin=await fetch(base+'/remote/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'desktop-user',password:'123456'})})
  assert.equal(desktopLogin.status,200)
  const desktopCookie=desktopLogin.headers.get('set-cookie').split(';')[0]
  const desktopSession=await(await fetch(base+'/remote/session',{headers:{cookie:desktopCookie}})).json()
  const desktopHeaders={cookie:desktopCookie,'X-Raven-Client':'remote-desktop','X-Raven-CSRF':desktopSession.csrf}
  await probeGateway(base,'local')
  const oldHealth=async()=>Response.json({service:'raven-watcher'})
  await assert.rejects(probeGateway(base,'local',oldHealth),/网页兼容模式/)
  await probeGateway(base,'web',oldHealth)
  assert.equal((await (await fetch(base+'/remote/health')).json()).desktopApi,apiVersion)
  const selected={origin:base,ensureCompatible:()=>probeGateway(base,'local')}
  const frontend=path.resolve(__dirname,'../frontend/dist')
  const handle=createWorkspaceHandler({
   root:frontend, connection:()=>selected,
   fileFetch:async target=>new Response(target),
   sessionFetch:(target,options)=>fetch(target,{...options,headers:{...Object.fromEntries(options.headers),cookie:desktopCookie}}),
  })
  const workspace='raven-remote://workspace'
  assert.match(await (await handle(new Request(workspace+'/'))).text(),/frontend\/dist\/index.html$/)
  assert.equal((await handle(new Request(workspace+'/assets/%2e%2e%2fpackage.json'))).status,404)
  assert.equal((await handle(new Request('raven-remote://other/api/settings'))).status,404)
  assert.equal((await (await handle(new Request(workspace+'/remote/session'))).json()).account.id,'desktop-user')
  const proxiedDocs=await handle(new Request(workspace+'/api/knowledge/libraries/user/documents',{
   method:'POST',headers:{origin:workspace,'X-Raven-CSRF':desktopSession.csrf},body:new Blob(['# fixture']),
  }))
  assert.equal(proxiedDocs.status,200)
  const proxyStream=await handle(new Request(workspace+'/api/runs/run/observe'))
  const proxyReader=proxyStream.body.getReader()
  assert.match(Buffer.from((await proxyReader.read()).value).toString(),/"text":"one"/)
  releaseObserver()
  assert.match(Buffer.from((await proxyReader.read()).value).toString(),/"type":"done"/)
  await proxyReader.cancel()
  const documents=base+'/api/knowledge/libraries/user/documents'
  assert.equal((await fetch(documents,{headers:{cookie:desktopCookie}})).status,403)
  assert.equal((await fetch(documents,{headers:desktopHeaders})).status,200)
  const form=new FormData()
  form.set('file',new Blob(['# host document']),'host.md')
  const upload=base+'/api/knowledge/libraries/user/documents'
  assert.equal((await fetch(upload,{method:'POST',headers:{...desktopHeaders,'X-Raven-CSRF':''}})).status,403)
  assert.equal((await fetch(upload,{method:'POST',headers:desktopHeaders,body:form})).status,200)
  assert.equal((await fetch(base+'/api/rag-tasks',{headers:desktopHeaders})).status,403)
  const noticeUrl=base+'/remote/task-notices'
  const submit={method:'POST',headers:{...desktopHeaders,'Content-Type':'application/json'},body:'{}'}
  assert.equal((await fetch(base+'/api/chat/submit',submit)).status,200)
  assert.match(noticeSubmit,/^[a-f0-9]{64}$/)
  assert.notEqual(noticeSubmit,desktopCookie.split('=')[1])
  const event={recipient:noticeSubmit,run:'ordinary-run',conversation:'ordinary-chat',status:'completed',approval:''}
  const waiting=fetch(noticeUrl,{headers:desktopHeaders,signal:AbortSignal.timeout(3000)})
  gateway.publishTaskNotice(event)
  gateway.publishTaskNotice(event)
  const delivered=await (await waiting).json()
  assert.equal(delivered.recipient,noticeSubmit)
  assert.equal(delivered.events.length,1)
  assert.equal(delivered.events[0].conversation,'ordinary-chat')
  assert.deepEqual((await (await fetch(noticeUrl+'?wait=0&after='+delivered.events[0].cursor,{headers:desktopHeaders})).json()).events,[])
  const secondLogin=await fetch(base+'/remote/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'desktop-user',password:'123456'})})
  const secondCookie=secondLogin.headers.get('set-cookie').split(';')[0]
  assert.deepEqual((await (await fetch(noticeUrl+'?wait=0',{headers:{...desktopHeaders,cookie:secondCookie}})).json()).events,[])
  assert.equal((await fetch(noticeUrl+'?wait=0',{headers:{cookie:desktopCookie}})).status,403)
  const phoneHeaders={cookie:desktopCookie,'Content-Type':'application/json','X-Raven-CSRF':desktopSession.csrf,'X-Raven-Upstream-Notice':noticeSubmit}
  assert.equal((await fetch(base+'/api/chat/submit',{...submit,headers:phoneHeaders})).status,200)
  assert.equal(noticeSubmit,undefined,'The gateway must ignore client-supplied upstream routing headers')
  let accepted=true, opened=''
  const shown=[]
  class FakeNotification extends EventEmitter {
   static isSupported(){return true}
   show(){shown.push(this)}
  }
  const notify=createTaskNotifier({Notification:FakeNotification,title:'Test',getPet:()=>({notifyTask:()=>accepted}),available:()=>true,onError:error=>{throw error}})
  const open=conversation=>{opened=conversation}
  await notify(desktopCookie,event,open)
  accepted=false
  await notify(desktopCookie,event,open)
  assert.equal(shown.length,0,'A pet acknowledgement must suppress native notification and replays')
  await notify(desktopCookie,{...event,run:'another-run'},open)
  assert.equal(shown.length,1)
  shown[0].emit('click')
  await Promise.resolve()
  assert.equal(opened,'ordinary-chat')
  console.log('Remote gateway passed: loopback lifecycle, password hashing, cookie/CSRF/origin protection, endpoint restrictions, settings conflict, streaming and session revocation.')
 }finally{await gateway.close();internal.closeAllConnections();await new Promise(resolve=>internal.close(resolve));assert.equal(path.dirname(await fs.realpath(directory)),await fs.realpath(path.join(__dirname,'../.cache')));await fs.rm(directory,{recursive:true,force:true})}
}
main().catch(error=>{console.error(error);process.exitCode=1})
