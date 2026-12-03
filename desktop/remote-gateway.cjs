/** Loopback-only browser gateway; credentials and native capabilities stay in Electron. */
const http = require('node:http')
const fs = require('node:fs/promises')
const path = require('node:path')
const { EventEmitter } = require('node:events')
const { randomBytes, randomUUID, scryptSync, timingSafeEqual, createHash } = require('node:crypto')
const { createRemoteSessions, SESSION_SECONDS } = require('./remote-sessions.cjs')
const { apiVersion: desktopApi } = require('./remote-client/local-workspace.cjs')
/** @typedef {{enabled:boolean,port:number,salt?:string,hash?:string}} RemoteConfig */
/** Bound a request before parsing credentials or proxying attachments. @param {import('node:http').IncomingMessage} req @param {number} limit @returns {Promise<Buffer>} */
async function body(req, limit = 1048576) {
  const chunks=[]; let size=0
  for await(const chunk of req) { size+=chunk.length; if(size>limit) { const error=new Error('请求内容过大'); error.status=413; throw error };chunks.push(chunk) }
  return Buffer.concat(chunks)
}
const factId = '[a-zA-Z0-9_-]+'
const factKind = '(?:memory|entity|relation)'
const cognitionRoutes = {
  GET: [new RegExp(`^/cognition/(?:memories|entities|relations|graph|entities/${factId}|facts/(?:entity|relation)/${factId})$`)],
  POST: [new RegExp(`^/cognition/(?:memories|entities|relations|facts/batch|entities/${factId}/merge(?:-preview)?|review/${factKind}/${factId}|review-all/(?:memory|graph))$`)],
  PUT: [new RegExp(`^/cognition/(?:(?:memories|entities|relations|quality)/${factId}|retention/${factKind}/${factId})$`)],
  DELETE: [new RegExp(`^/cognition/facts/${factKind}/${factId}$`)],
}
const remoteDesktopRoutes = {
  GET: [/^\/cognition\/recall-scopes$/, new RegExp(`^/knowledge/(?:folders|embedding|libraries/${factId}/(?:documents|jobs)|documents/${factId}/preview)$`)],
  POST: [/^\/retrieval\/test$/, /^\/cognition\/recall-scopes\/(?:preview|confirm)$/, new RegExp(`^/knowledge/(?:folders/scan|rebuild-all(?:/cancel)?|embedding/test|libraries(?:/${factId}/documents)?|documents/${factId}/(?:update|rebuild)|jobs/${factId}/(?:cancel|retry))$`)],
  PUT: [/^\/cognition\/recall-scopes$/, /^\/retrieval\/knowledge\/item-mark$/, new RegExp(`^/knowledge/(?:folders|embedding|libraries/${factId})$`)],
  DELETE: [new RegExp(`^/knowledge/(?:libraries|documents|jobs)/${factId}$`)],
}
/** Route desktop UI requests only to the authenticated account's service. */
function allowed(method,url,accountBound = false,remoteDesktop = false) {
  if(url.includes('%') || url.includes('..') || url.includes('\\')) return false
  if(accountBound && remoteDesktop && remoteDesktopRoutes[method]?.some(rule => rule.test(url))) return true
  if(accountBound && cognitionRoutes[method]?.some(rule => rule.test(url))) return true
  const id='[a-zA-Z0-9_-]+'
  const rules={
    GET:[/^\/chat-search$/,new RegExp(`^/cognition/messages/${id}/extractions(/${id}/diagnostic)?$`),/^\/chat-drafts$/,new RegExp(`^/(knowledge|cognition)/citations/${id}$`),/^\/settings$/, /^\/tools$/, /^\/skills$/, /^\/knowledge\/libraries$/, /^\/cognition\/settings$/, /^\/conversations$/, new RegExp(`^/conversations/${id}/(messages|message-window|active-run)$`),new RegExp(`^/runs/${id}/(observe|poll)$`),new RegExp(`^/chat-attachments/${id}(/(content|preview|layout))?$`),new RegExp(`^/tool-artifacts/${id}(/(content|preview|layout))?$`)],
    POST:[/^\/chat\/submit$/, /^\/chat\/telemetry$/, /^\/conversations$/, /^\/runs$/, new RegExp(`^/runs/${id}/cancel$`), new RegExp(`^/runs/${id}/tool-confirmation/${id}/skip$`),new RegExp(`^/conversations/${id}/discussion/continue$`),new RegExp(`^/conversations/${id}/messages/${id}/regenerate$`),new RegExp(`^/conversations/${id}/messages/delete$`),new RegExp(`^/connections/${id}/activate$`),/^\/chat-attachments$/],
    PUT:[new RegExp(`^/chat-drafts/${id}$`),/^\/settings$/, /^\/settings\/theme$/, /^\/personas$/,new RegExp(`^/conversations/${id}/(title|pin|model|persona|memory|archive|workspace-active)$`)],
    DELETE:[new RegExp(`^/conversations/${id}$`),new RegExp(`^/connections/${id}$`),new RegExp(`^/chat-attachments/${id}$`)],
  }
  return (method === 'GET' && (url === '/conversations/archived' || /^\/chat\/submissions\/[a-zA-Z0-9-]{1,80}$/.test(url))) ||
    (rules[method]||[]).some(rule=>rule.test(url))
}
/** Hash only saved public settings for optimistic remote editing. @param {unknown} value @returns {string} */
function revision(value, domain = 'all') {
  const fields={general:['normalize_input','tools_enabled','welcome_message','general_prompt','discussion'],theme:['theme'],personas:['personas','default_persona_id'],models:['connections','active_connection_id'],web:['web']}
  const selected=fields[domain]?Object.fromEntries(fields[domain].map(key=>[key,value[key]])):value
  return createHash('sha256').update(JSON.stringify(selected)).digest('hex')
}
/** @param {{directory:string,frontend:string,request:Function,runtime:()=>{baseUrl:string,token:string,version:string},commands:Record<string,Function>}} options @returns {{start:()=>Promise<void>,close:()=>Promise<void>,status:()=>object,configure:(value:RemoteConfig & {password?:string})=>Promise<object>}} */
function createRemoteGateway(options) {
  const file=path.join(options.directory,'remote-access.json')
  /** @type {RemoteConfig} */
  let config={enabled:false,port:8765}
  let server, lastError=''
  const sessions=createRemoteSessions({directory:options.directory}), failures=new Map(), sockets=new Set()
  const taskNotices = new Map(), taskEvents = new EventEmitter()
  let settingsQueue=Promise.resolve()
  /** Keep a bounded replay window for each originating login session. */
  function publishTaskNotice(value) {
    const { recipient, run, conversation, status, approval } = value
    if (!server?.listening || !/^[a-f0-9]{64}$/.test(recipient)) return
    const events = taskNotices.get(recipient)?.events ?? []
    if (events.some(event => event.run === run && event.status === status && event.approval === approval)) return
    taskNotices.delete(recipient)
    taskNotices.set(recipient, { expires: Date.now() + 120000,
      events: [...events.slice(-31), { cursor: randomUUID(), run, conversation, status, approval }] })
    if (taskNotices.size > 64) taskNotices.delete(taskNotices.keys().next().value)
    taskEvents.emit(recipient)
  }
  /** Resume notification delivery after a dropped response without consuming another device's events. */
  async function readTaskNotices(res, recipient, cursor, wait) {
    const read = () => {
      const entry = taskNotices.get(recipient)
      if (!entry || entry.expires <= Date.now()) return []
      return entry.events.slice(entry.events.findIndex(item => item.cursor === cursor) + 1)
    }
    const events = read()
    if (events.length || !wait) return events
    if (taskEvents.listenerCount(recipient)) return null
    await new Promise(resolve => {
      const complete = () => { clearTimeout(timer); taskEvents.off(recipient, complete); res.off('close', complete); resolve() }
      const timer = setTimeout(complete, 15000)
      taskEvents.once(recipient, complete)
      res.once('close', complete)
    })
    return read()
  }
  /** @returns {object} */
  function status(){ return {enabled:config.enabled,port:config.port,has_password:!!config.hash,running:!!server?.listening,error:lastError,url:`http://127.0.0.1:${config.port}`} }
  /** @param {import('node:http').ServerResponse} res @param {number} code @param {unknown} value @param {object} headers */
  function json(res,code,value,headers={}) { res.writeHead(code,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store',...headers});res.end(JSON.stringify(value)) }
  /** Serialize config mutations so stale drafts cannot race past revision validation. @param {()=>Promise<unknown>} action @returns {Promise<unknown>} */
  function serial(action){ const work=settingsQueue.catch(()=>{}).then(action);settingsQueue=work;return work }
  /** Bind persisted login records to the currently configured password without storing the password. @returns {string} */
  function sessionBinding(){ if(options.accounts)return options.accounts.binding();return config.hash?createHash('sha256').update(`${config.salt}:${config.hash}`).digest('hex'):'' }
  /** @param {import('node:http').IncomingMessage} req @param {import('node:http').ServerResponse} res */
  async function handle(req,res) {
    res.setHeader('X-Content-Type-Options','nosniff');res.setHeader('Referrer-Policy','no-referrer');res.setHeader('X-Frame-Options','DENY')
    try {
      const url=new URL(req.url,'http://localhost'), route=url.pathname
      if (route === '/downloads/index.json' || route.startsWith('/downloads/files/')) {
        if (!['GET', 'HEAD'].includes(req.method)) return json(res, 405, { detail: '请求方法不支持' })
        if (!options.downloads) return json(res, 404, { detail: '暂无客户端下载' })
        if (route === '/downloads/index.json') return json(res, 200, await options.downloads.listPublic())
        const match = /^\/downloads\/files\/([a-f0-9-]+)\/([a-f0-9-]+)$/.exec(route)
        if (match && await options.downloads.download(req, res, match[1], match[2])) return
        return json(res, 404, { detail: '安装包已下架或不存在' })
      }
      const forwarded=req.headers['x-forwarded-proto']
      const secure=forwarded==='https'
      const origin=req.headers.origin
      // Cloudflared preserves Host; do not trust X-Forwarded-Host from arbitrary clients.
      if(origin && new URL(origin).host!==req.headers.host) return json(res,403,{detail:'访问来源无效'})
      if(req.headers['sec-fetch-site']==='cross-site' && route!=='/download') return json(res,403,{detail:'不允许跨站访问'})
      if(route==='/remote/health' && req.method==='GET') return json(res,200,{service:'raven-watcher',desktopApi,mobileApi:1})
      if(route==='/remote/login' && req.method==='POST') {
        const value=JSON.parse((await body(req,8192)).toString())
        return await serial(async()=>{
          if(options.accounts&&!options.accounts.ready())return json(res,503,{detail:'请先在桌面完成ravenAdmin账户设置'})
          const address=req.socket.remoteAddress||'loopback', attempts=failures.get(address)||{count:0,until:0}
          if(attempts.until>Date.now() && attempts.count>=8) return json(res,429,{detail:'尝试过于频繁，请十分钟后重试'})
          if(typeof value.password!=='string' || value.password.length>1024 || (!config.hash && !options.accounts) || !config.enabled) return json(res,401,{detail:options.accounts?'用户名或密码错误':'访问密码错误'})
          const account=options.accounts?.authenticate(value.username,value.password)
          const valid=options.accounts?!!account:timingSafeEqual(scryptSync(value.password,config.salt,32),Buffer.from(config.hash,'hex'))
          if(!valid) { failures.set(address,{count:attempts.until>Date.now()?attempts.count+1:1,until:Date.now()+600000});return json(res,401,{detail:options.accounts?'用户名或密码错误':'访问密码错误'}) }
          failures.delete(address)
          const {token}=await sessions.issue(account?{accountId:account.id,accountRevision:account.revision}:undefined)
          return json(res,200,{authenticated:true},{'Set-Cookie':`raven_session=${token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=${SESSION_SECONDS}${secure?'; Secure':''}`})
        })
      }
      const cookie=/\braven_session=([a-f0-9]{64})(?:;|$)/.exec(req.headers.cookie||''), session=cookie&&sessions.get(cookie[1])
      const authenticated=!!session&&(!options.accounts||options.accounts.valid(session))
      const noticeRecipient = authenticated && req.headers['x-raven-client'] === 'remote-desktop'
        ? createHash('sha256').update('desktop-task-notice:' + cookie[1]).digest('hex') : ''
      if (route === '/remote/task-notices' && req.method === 'GET') {
        if (!authenticated) return json(res,401,{detail:'登录已过期，请重新登录'})
        if (!noticeRecipient) return json(res,403,{detail:'仅远程桌面支持任务通知'})
        const events = await readTaskNotices(res, noticeRecipient, url.searchParams.get('after'), url.searchParams.get('wait') !== '0')
        if (res.destroyed) return
        if (!sessions.get(cookie[1]) || (options.accounts && !options.accounts.valid(session))) return json(res,401,{detail:'登录已过期，请重新登录'})
        if (events === null) return json(res,409,{detail:'当前会话已有通知连接'})
        return json(res,200,{events,recipient:noticeRecipient})
      }
      const service=authenticated&&options.accounts?await options.resolveAccount(session.accountId):options
      if(route==='/remote/session') return authenticated?json(res,200,{baseUrl:'/api',token:'',csrf:session.csrf,web:true,version:service.runtime().version,account:options.accounts?.public(session.accountId)}):json(res,401,{detail:'请登录渡鸦'})
      if(route.startsWith('/api/')||route.startsWith('/remote/')) {
        if(!authenticated) return json(res,401,{detail:'登录已过期，请重新登录'})
        if(!['GET','HEAD'].includes(req.method) && req.headers['x-raven-csrf']!==session.csrf) return json(res,403,{detail:'会话校验失败，请刷新页面'})
        if(route==='/remote/pet-activity' && req.method==='GET') return json(res,200,
          noticeRecipient ? await service.request('/desktop/pet-activity?recipient='+noticeRecipient) : {state:'idle'})
        if(route==='/remote/account' && options.accounts){
          if(req.method==='GET')return json(res,200,options.accounts.public(session.accountId))
          if(req.method==='POST'){const result=await options.accounts.update(session.accountId,JSON.parse((await body(req,8192)).toString()));return json(res,200,result)}
          return json(res,405,{detail:'请求方法不支持'})
        }
        if(route==='/remote/accounts/rename' && req.method==='POST' && options.accounts){
          if(!options.accounts.public(session.accountId)?.admin) return json(res,403,{detail:'仅管理员可编辑账户昵称'})
          const value=JSON.parse((await body(req,8192)).toString())
          return json(res,200,await options.accounts.rename(session.accountId,value.id,value.name))
        }
        if(route==='/remote/accounts/moderation' && req.method==='POST' && options.accounts){
          if(!options.accounts.public(session.accountId)?.admin) return json(res,403,{detail:'仅管理员可修改内容校验设置'})
          const value=JSON.parse((await body(req,8192)).toString())
          return json(res,200,await options.accounts.setModeration(session.accountId,value.id,value.enabled))
        }
        if(route==='/remote/accounts' && ['GET','POST'].includes(req.method) && options.accounts){
          if(!options.accounts.public(session.accountId)?.admin) return json(res,403,{detail:'仅管理员可管理账户'})
          if(req.method==='GET') return json(res,200,options.accounts.list())
          const value=JSON.parse((await body(req,8192)).toString())
          return json(res,200,await options.accounts.create(value))
        }
        if(route==='/remote/logout'&&req.method==='POST'){await sessions.revoke(cookie[1]);return json(res,200,{saved:true},{'Set-Cookie':`raven_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0${secure?'; Secure':''}`})}
        if(route==='/remote/rpc'&&req.method==='POST') {
          const value=JSON.parse((await body(req)).toString()), action=Object.hasOwn(service.commands,value.command)?service.commands[value.command]:undefined
          if(!action) return json(res,403,{detail:'远程访问不支持此操作'})
          if(['saveConnection','saveWebSettings'].includes(value.command)) return await serial(async()=>{
            const domain=value.command==='saveConnection'?'models':'web'
            if(req.headers['x-raven-revision']!==revision(await service.request('/settings'),domain)) return json(res,409,{detail:'设置已在其他设备修改，请保留草稿并重新加载后再保存'})
            const result=await action(value.params);return json(res,200,result,{'X-Raven-Revision':revision(await service.request('/settings'),domain)})
          })
          return json(res,200,await action(value.params))
        }
        const hostApproval = req.method === 'POST' && /^\/api\/runs\/[a-zA-Z0-9_-]+\/(?:(?:command-approval|workspace-approval)\/[a-zA-Z0-9_-]+|tool-confirmation\/[a-zA-Z0-9_-]+\/enable)$/.test(route)
        if (hostApproval && !options.accounts?.public(session.accountId)?.admin) return json(res,403,{detail:'仅管理员可处理主机审批'})
        if(!route.startsWith('/api/') || (!hostApproval && !allowed(req.method,route.slice(4),Boolean(options.accounts && session.accountId),req.headers['x-raven-client']==='remote-desktop'))) return json(res,403,{detail:'此模块仅可在桌面端管理'})
        const target=route.slice(4)+url.search
        const isSettingsWrite=(!['GET','HEAD'].includes(req.method))&&(/^\/(settings|personas)(\/|$)/.test(route.slice(4))||/^\/connections\//.test(route.slice(4)))
        const domain=target.startsWith('/personas')?'personas':target.startsWith('/connections')?'models':target==='/settings/theme'?'theme':'general'
        const transfer=async()=>{
          if(isSettingsWrite && req.headers['x-raven-revision']!==revision(await service.request('/settings'),domain)) return json(res,409,{detail:'设置已在其他设备修改，请保留草稿并重新加载后再保存'})
          const runtime=service.runtime(),headers={Authorization:`Bearer ${runtime.token}`,'X-Raven-Upstream-Remote':'1'}
          if(noticeRecipient) headers['X-Raven-Upstream-Notice']=noticeRecipient
          if(req.headers['content-type']) headers['Content-Type']=req.headers['content-type']
          const content=['GET','HEAD'].includes(req.method)?undefined:await body(req,40*1024*1024)
          const upstreamController=new AbortController()
          res.once('close',()=>upstreamController.abort())
          const upstream=await fetch(runtime.baseUrl+target,{method:req.method,headers,body:content,signal:AbortSignal.any([upstreamController.signal,AbortSignal.timeout(12*3600000)])})
          res.statusCode=upstream.status
          for(const name of ['content-type','content-disposition']) if(upstream.headers.has(name)) res.setHeader(name,upstream.headers.get(name))
          res.setHeader('Cache-Control','no-store');res.setHeader('X-Accel-Buffering','no')
          if(route==='/api/settings' && req.method==='GET') {
            const value=await upstream.json()
            return json(res,upstream.status,value,{'X-Raven-Revisions':JSON.stringify(Object.fromEntries(['general','theme','personas','models','web'].map(key=>[key,revision(value,key)])))})
          }
          if(isSettingsWrite) res.setHeader('X-Raven-Revision',revision(await service.request('/settings'),domain))
          const reader=upstream.body?.getReader()
          if(!reader) return res.end()
          res.on('close',()=>{void reader.cancel().catch(()=>{})})
          while(!res.destroyed) {const part=await reader.read();if(part.done) break;if(!res.write(Buffer.from(part.value))) await new Promise(resolve=>{res.once('drain',resolve);res.once('close',resolve)})}
          res.end()
        }
        return await (isSettingsWrite?serial(transfer):transfer())
      }
      if(req.method!=='GET'&&req.method!=='HEAD') return json(res,405,{detail:'请求方法不支持'})
      const relative=route==='/' || route==='/download' ? 'index.html' : decodeURIComponent(route).slice(1)
      if(relative.includes('\\')||relative.split('/').some(item=>item==='..'||item.startsWith('.'))) return json(res,404,{detail:'文件不存在'})
      const target=path.resolve(options.frontend,relative)
      if(!target.startsWith(path.resolve(options.frontend)+path.sep)) return json(res,404,{detail:'文件不存在'})
      const data=await fs.readFile(target).catch(()=>null)
      if(!data) return json(res,404,{detail:'页面不存在，请先构建前端'})
      const mime={'.html':'text/html; charset=utf-8','.js':'text/javascript','.mjs':'text/javascript','.css':'text/css','.png':'image/png','.svg':'image/svg+xml','.ico':'image/x-icon','.woff2':'font/woff2'}[path.extname(target)]||'application/octet-stream'
      res.setHeader('Content-Type',mime);res.setHeader('Cache-Control','no-cache');res.end(req.method==='HEAD'?undefined:data)
    } catch(error) { if(!res.headersSent) json(res,error.status||400,{detail:error.status===413?'附件或请求超过40MiB限制':'请求未完成，请检查配置后重试'});else res.destroy() }
  }
  /** Close listeners and active streams without cancelling model tasks. @returns {Promise<void>} */
  async function close(){if(server){const current=server;server=undefined;for(const socket of sockets) socket.destroy();await new Promise(resolve=>current.close(resolve))}await sessions.flush() }
  /** Start an optional loopback listener; a port conflict does not close the desktop app. @returns {Promise<void>} */
  async function listen(){if(!config.enabled)return;try{server=http.createServer((req,res)=>{void handle(req,res)});server.on('connection',socket=>{sockets.add(socket);socket.on('close',()=>sockets.delete(socket))});await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(config.port,'127.0.0.1',resolve)});lastError=''}catch{await close();lastError='远程访问端口不可用，请更换端口后重试'} }
  /** Validate and save desktop-only remote access options. @param {RemoteConfig & {password?:string}} value @returns {Promise<object>} */
  async function configure(value){
    return serial(async()=>{
      if(typeof value.enabled!=='boolean'||!Number.isInteger(value.port)||value.port<1024||value.port>65535) throw new Error('端口需为1024–65535')
      const next={...config,enabled:value.enabled,port:value.port}
      if(value.password){if(typeof value.password!=='string'||value.password.length<6||value.password.length>12)throw new Error('访问密码需为6–12个字符');next.salt=randomBytes(16).toString('hex');next.hash=scryptSync(value.password,next.salt,32).toString('hex')}
      if(next.enabled&&!next.hash&&!options.accounts)throw new Error('请先设置访问密码')
      const revoke=(!options.accounts&&!!value.password)||!next.enabled||!config.enabled
      await fs.writeFile(file+'.tmp',JSON.stringify(next),{mode:0o600});await fs.rename(file+'.tmp',file);config=next
      if(revoke) await sessions.reset(sessionBinding())
      await close();await listen();return status()
    })
  }
  /** Restore saved listener options without exposing password hashes to the renderer. @returns {Promise<void>} */
  async function start(){try{const value=JSON.parse(await fs.readFile(file,'utf8'));if(typeof value.enabled==='boolean'&&Number.isInteger(value.port)&&value.port>=1024&&value.port<=65535&&(!value.enabled||options.accounts||(/^[a-f0-9]{64}$/.test(value.hash)&&/^[a-f0-9]{32}$/.test(value.salt))))config={enabled:value.enabled,port:value.port,salt:value.salt,hash:value.hash}}catch{}await sessions.restore(sessionBinding());await listen()}
  return {start,close,status,configure,publishTaskNotice}
}
module.exports={createRemoteGateway,allowed,revision}
