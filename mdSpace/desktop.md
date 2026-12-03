# 桌面与打包模块

## 说明

Electron 主机开发版和安装版使用 `%APPDATA%/Raven-Watcher/Raven-Watcher-electron`。主进程在初始化前设置 `userData` 和 `sessionData`；开发控制器和 Quick Tunnel 使用同一根目录解析规则。旧根目录资料保留，业务数据通过管理员整站备份导入。

### 2026-11-05 崩溃诊断与安全开发重启
统一日志放在当前用户数据根目录logs/，默认%APPDATA%/Raven-Watcher/Raven-Watcher-electron/logs；开发指定--user-data-dir时使用该目录，所有账户后端通过RAVEN_DIAGNOSTIC_ROOT共用根日志目录。桌面、开发控制器及Python后端按进程和UTC日期写JSONL；单文件约2MB、每进程每日最多4个轮转段。仅保留今天及前6个UTC日期（最多7天），启动和运行期间每小时清理过期文件，不删除非本模块文件。
记录主进程未捕获异常/警告、页面崩溃与无响应、GPU等子进程退出、主后端及账户后端的PID/退出码/信号、启动和退出阶段；Python原生故障启用faulthandler，stderr只保留堆栈位置和异常类型，避免保存源码字面量。日志脱敏认证信息，不记录模型密钥、聊天正文、工具参数和返回正文。故障日志与任务ID/工具阶段可按时间和PID关联；诊断失败不影响应用原有错误处理。
开发文件变更记录具体路径、类型和前后内容指纹；手动重启、文件触发重启、正常退出、后端异常、页面崩溃分别标识，不再统一提示“桌面或后端源码已变化”。通过私有父子管道检查所有账户后端，查询、工具、任务标题/记忆提取等后台任务未结束或状态未知时延后重启；各后端空闲后临时阻止新增写请求，随后受控退出并重新启动。真实崩溃仅留存原原因，不伪造源码变更或新增无限自动重启。
已通过7天清理/轮转/脱敏专项、真实Electron页面崩溃及后端终止测试；开发启动回归覆盖持续模型输出时文件变化被延后、停止后才重启，以及Vue热更新和进程清理。


### 2026-11-04 账户设置、认领与多端路由
首次打开先设置ravenAdmin密码，未登录不挂载业务页面、不返回业务IPC运行凭证。无默认密码；密码6–12字符，不要求混合类别。账户名不可改，昵称可改；新账户名3–32位字母/数字/下划线、大小写不重复。通用设置增加账户卡片，桌面管理员可新增账户；各账户修改自己昵称/密码、退出或切换，桌面侧栏也提供切换入口。普通账户不能修改全局远程入口或创建账户，手机不开放注册。注册表损坏时拒绝重新认领，提示从备份恢复。
旧数据归属以accounts.json中的legacy账户记录固定为ravenAdmin，沿用%APPDATA%/Raven-Watcher/Raven-Watcher-electron/raven-watcher.sqlite3及业务目录，避免已有绝对路径失效。用户首次提交密码时，先在account-backups/<随机ID>/执行SQLite一致性备份并检查integrity_check，再复制attachments/knowledge/memory/tools/skills/workspaces；备份失败不创建账户。原文件始终保留，成功后原目录仅作为主账户工作区；新账户目录是accounts/<随机ID>/，其默认配置不继承主账户模型密钥，开发模式的项目knowledge/user也不会自动喂给新账户。
主程序登录只保留在 Electron 主进程内存中。窗口缩到托盘、刷新页面和仅重启后台服务时保留当前登录。主进程重启、退出或切换账号后须验证密码，升级后旧版桌面 Cookie 和 desktop-auth/remote-sessions.json 不再用于认证。换密或账号撤销会使旧身份失效，成功导入整站备份后本机须重新登录。移动端和远程桌面继续使用独立的固定 24 小时会话，主服务重启后恢复剩余有效期。全局 remote-access.json 保存端口和访问开关。
网关在完成身份校验后为每个请求捕获账户runtime/request/固定RPC，手机之间和桌面账户切换均不串用凭据；跨账户的聊天/任务/附件ID在目标账户服务中不存在。首次认领只在用户桌面提交密码时执行，本轮开发测试未触及真实AppData。云端多进程部署、账户删除/找回密码、操作系统级隔离不属于本阶段；个人数据随包命令仍按原数据根目录打包主账户，不能当作所有账户的整站备份，其他账户可使用其既有知识/记忆导出能力。

### 2026-11-04 后台对话与消息清理
桌面界面观察输出统一走独立SSE `/observe`，切换/刷新不再通过断流取消任务；后端支持不同会话并行生成。显式停止仅取消对应任务，编辑/重试不再拦截其他会话任务。聊天标题最右侧提供刷新，移除聊天区域自定义右键刷新菜单，左侧对话菜单保留。
浏览器网关白名单新增POST `/conversations/{id}/messages/delete`，继续要求现有登录Cookie、Origin和CSRF校验。整段会话删除与消息组删除使用统一来源清理服务，确认后可取消所选会话运行任务再删除；消息组接口不暴露任意SQL或跨会话消息删除能力。手机侧窄抽屉和原生壳变化见mobile-android.md。

目标：双击使用，由应用管理后端。0.7.0 更名渡鸦 Raven-Watcher，appId=local.raven.watcher，package name=raven-watcher，可执行文件 Raven-Watcher.exe，按需安装包 Raven-Watcher-<version>-x64-Setup.exe。默认用户数据目录 %APPDATA%/Raven-Watcher/Raven-Watcher-electron，数据库 raven-watcher.sqlite3。

## 2026-11-02 个人数据随包迁移
历史带数据安装包可继续读取随包备份。新版本的 `pack` 和 `dist` 生成普通应用包。迁移请从桌面设置全量导出 `.raven`，或导入 Electron 与 Go 的整站备份并选择恢复范围。 [构建说明](../packaging/BUILD.md#管理员整站备份与迁移)

`desktop/data-package.cjs` 管理AES-256-GCM+scrypt信封和业务目录替换事务；`migration-password.*` 提供隔离、沙箱密码窗口，密码不进参数、文件或日志。SQLite备份删除原凭据密文及历史副本并VACUUM；原始密钥只在内存中解密，与业务ZIP一起加密。归档仅允许数据库、attachments/knowledge/memory/tools/skills/workspaces，拒绝路径穿越、Windows设备路径、链接、超限、哈希及新版本库。只重定位知识目录/文件路径字段，不替换聊天或人格正文。

`bundled-data.cjs` 在后端启动前询问导入/保留，覆盖前完整备份，按数据包ID记忆选择。新机器重加密密钥，目标OS上下文与浏览器缓存保留；事务日志支持失败回滚和下次启动恢复，重复导入使用独立事务ID。托盘可重新导入并重启。普通版本无seed资源时不弹出迁移提示，仍会先恢复未完成事务。

## 固定域名访问
开启主机的浏览器访问后，按[固定域名访问](../packaging/BUILD.md#固定域名访问)配置自己的域名和隧道。

## 2026-11-03 浏览器入口

2026-11-04 登录保持更新：desktop/remote-sessions.cjs负责24小时固定期限、会话数量上限32及串行原子持久化。用户数据目录remote-sessions.json保存Cookie令牌的SHA256摘要、CSRF和绝对到期时间，单口令旧版绑定remote-access.json口令指纹，账户版改为绑定注册表binding及各账户revision；不保存可用Cookie原值或密码明文，不把会话返回前端状态或随个人数据包迁移。首次升级旧内存会话需重新登录一次；普通服务重启恢复后不重置到期时间，不按活跃请求自动续期。过期、损坏、格式不符或口令指纹不匹配的记录不授予访问。退出/换密撤销写盘成功后才确认操作，正常退出仅等待写入并关闭监听。登录与配置修改共用串行队列，避免旧口令验证与换密交错签发新会话。
`desktop/remote-gateway.cjs` 提供可选固定端口HTTP入口，默认关闭，仅绑定127.0.0.1；desktop/main在后端与安全存储恢复后启动，退出时回收监听和连接。桌面通用设置经固定remote:status/remote:configure IPC管理enabled/port/password，配置存在用户目录remote-access.json，口令仅存盐与scrypt散列，状态不返回散列。入口失败不关闭桌面，状态显示端口错误。

浏览器与APK使用固定24小时HttpOnly/SameSite会话Cookie（Max-Age=86400），Tunnel HTTPS下设置Secure，写请求校验CSRF及同源Origin，登录失败限速；正常关闭/重启、刷新网页及只改端口保留剩余有效期，主动退出撤销当前会话，账户换密仅撤销该账户会话，关闭远程访问撤销全部手机会话。网关仅代理聊天、附件、只读能力目录及四项设置所需路径；原生目录、凭据读取、工具/技能/知识/记忆/图谱维护不对远程开放。内部动态端口和启动令牌由网关注入，浏览器无法取得。固定RPC复用本机模型密钥加密保存、模型测试/列表及联网配置逻辑，静态前端从已构建资源提供。

手机和桌面共用本机业务数据，不复制数据库、不引入Redis或MQTT。设置按通用/主题/人格/模型/联网域返回版本散列，远程写入先检查对应域基线，冲突返回409而非覆盖；远程设置写入在网关串行处理。cloudflared沿用用户安装，无域名时使用Quick Tunnel。浏览器输出默认为/runs/{id}/poll的JSON长轮询，APK可在地址页显式开启/runs/{id}/observe独立SSE；网关同时允许这两种只读输出端点并注入内部令牌；连接关闭时中止其代理读取，不取消模型。仅输出期间请求，桌面仍用SSE。tunnel/start-quick.mjs检查本机入口后以独立quick.yml启动，支持--port/--cloudflared/--check，不登录、不改DNS；有固定域名时，使用自己的隧道及本地配置。Quick Tunnel 可用于临时访问。具体命令见packaging/BUILD.md。

2026-11-03密码规则补充：仅浏览器访问的新密码/替换密码改为6–12个字符，不限制必须混合字符类别。remote-gateway.configure执行最终校验；现有盐与scrypt散列存储不迁移、不清空。登录继续兼容旧长密码，端口等设置留空密码时继续保留原散列；主动换密后旧会话失效。随包迁移密码规则不受此修改影响。

## 远程桌面构建与系统集成

远程桌面在本机运行 Electron 外壳，使用 HTTPS 连接主机网关。开发、目录版和安装包命令见 [远程桌面构建说明](../packaging/BUILD.md#渡鸦远程桌面)，目录版及 NSIS 安装包位于 `release/remote/<版本>/`。关闭窗口时远程桌面隐藏到托盘。托盘菜单提供恢复窗口、失焦时隐藏及退出程序。

同一安装包由「服务地址」保存 HTTPS 地址及界面模式。默认本地界面使用 Electron 的 `raven-remote://workspace/` 加载随包 Vue 资源，原有 `/api/` 与 `/remote/` 请求由主进程转发至选定的 HTTPS 主机。网页兼容模式直接加载该主机网页。两者共用 Electron 会话分区里的主机 Cookie，并继续沿用主机的认证、CSRF、账号权限和远程模块筛选。本地模式预检主机的 `desktopApi` 版本，断线可在原窗口重连，版本不兼容时由用户手动切换。

两种桌面的任务栏和托盘图标由 `desktop/window-controls.cjs` 统一管理。Windows 优先读取 `SystemUsesLightTheme`，启动和系统设置变化时更新图标，读取失败时回退到 Electron 的系统主题。应用主题独立控制界面和聊天 Logo。

普通聊天完成、任务失败和等待审批沿用同一通知通道。主机任务由主机投递。远程任务由网关按提交任务的登录会话分发，短暂断线后以游标恢复并去重。手机不订阅桌面通知。桌宠接收成功或失败状态后接管这两类提醒，审批使用系统通知。点击通知恢复窗口，当前登录身份匹配时打开相应聊天。

## 布局/结构
- desktop/：窗口、安全桥接、子进程和 OS 加密密钥。
- packaging/dev.mjs：开发命令入口；packaging/development.mjs 管理 Vite、桌面进程、源码监听及退出清理，不预构建页面。
- packaging/build-backend.mjs：打包后端并复制标准库 Python 运行环境。 后端 features.json 资源以项目根目录的绝对路径传给 PyInstaller，避免 --specpath build 使相对资源路径错误落入 build/backend。
- packaging/electron-builder.yml：Windows x64 NSIS 安装包；按 release/<version>/ 分目录输出，避免覆盖运行中的旧目录版。

## 说明示意图
打开应用 → 启动后端 → 认证就绪检测 → 解密密钥到内存 → 打开窗口。退出 → 取消任务 → 关闭数据库 → 回收进程。

## 交互
2026-10-30：新增固定chat:paste-files IPC，仅在用户于输入框粘贴且浏览器未提供File/普通文本时调用。Windows识别FileNameW和Unicode CF_HDROP，校验最多10个剩余槽位、格式、普通文件及大小，有界读取后以认证multipart发送至本机附件模块。主进程返回逐文件成功元数据或错误，不暴露任意文件读取通道、不返回File/Buffer代理。普通剪贴板图片走Chromium File上传；其他平台保留浏览器粘贴和文件选择，原生文件列表桥返回空。不新增运行时依赖，不改变密钥、托盘或打包方式；附件文件写入每用户attachments目录。
开发准备：npm install；uv venv .venv --python 3.12；uv pip install --python .venv/Scripts/python.exe -r backend/requirements-lock.txt。开发启动 npm run dev；默认目录包 npm run pack，输出 release/<版本号>/win-unpacked；安装包仅按需执行 npm run dist。详细准备、命令与验证见 [构建说明](../packaging/BUILD.md)。以上命令用于开发，最终使用者只运行安装后的程序。

## 状态/异常
启动超时或缺少二进制时允许重试；OS 密钥存储不可用时不降级明文。0.1.1 将各方案密钥分别加密并存为 SQLite documents.credentials 密文映射；旧 credential.bin 自动导入默认方案并保留原文件作备份，已存在新密文时不重复导入。测试密钥只在内存中用于当前探测，不进入持久层。0.6.0 搜索无需密钥，停止读取旧 web_credential，web:save/test 管理引擎偏好，runtime 提供真实版本；模型密钥保险库保持独立。web:open 仅打开用户点击的有效 HTTP(S) 来源，不开放通用 IPC 或任意导航。打包后不依赖系统 Python。Windows 优先使用本用户安装，卸载默认保留数据。动态工具仅使用随包标准库，不自动安装依赖。

## 验收标准
- 验证生产页面、后端程序、标准库解释器随包存在。
- 用未安装 Python/Node 的干净机器安装，测试启动、退出、重新打开、停止任务、数据保留。
- 本地目录包启动不能替代干净机器安装验收。

## 其他
### 2026-10-28 开发热更新
2026-11-05：开发重启监听改为源码SHA-256内容比较，防抖合并同一次保存事件；内容相同、仅时间戳变化、缓存及工具运行产物不重启。监听desktop的JS/CJS/MJS、backend/app的Python和features.json、tools的Python和tools.json；每次真实变更打印文件路径及新增/修改/删除类型。仅允许实际文件内容变更触发受控重启；任务运行中或状态未知时延后，确认各账户空闲后再重启。source-watcher.mjs独立维护快照与清理监听，原Vue热更新路径不变。
2026-11-05：未打包的开发主窗口注册F12，切换右侧停靠的开发者工具；打开时保持应用焦点，长按重复事件忽略。打包运行不注册该快捷键。通过Electron原生sendInputEvent验证连续打开、关闭；浏览器CDP键盘模拟不作为主进程快捷键验证依据。
npm run dev 先创建本机 Vite，再以 RAVEN_DEV_SERVER_URL 打开 Electron，沿用现有虚拟环境后端及用户数据。Vue/样式/模块走 Vite HMR；desktop 的 JS/CJS/MJS 和 backend/app 的 Python 变更防抖重启，旧实例退出后再启动。packaging/dev.mjs 是 CLI，development.mjs 暴露有类型的会话生命周期；desktop/development.cjs 校验开发 URL 并通过随机私有命名管道感知父进程与退出请求，解决 Windows GUI stdin 会提前关闭的问题。Electron 仍通过自己的 stdin 所有权管道管理 Python。
IPC 与导航仅信任当前顶层工作区文档；开发 URL 必须是带端口的 127.0.0.1 HTTP 根地址，发布包忽略开发环境变量。后端仅在显式 dev-origin 下开放这一个来源的 CORS，仍校验每次启动 token；Vite 仅在 serve 模式允许本机 API/HMR 的 connect-src，生产 HTML CSP 不变。
退出入口统一清理监听器、命名管道、Electron/Python 进程与 Vite；优先正常退出并等待后端，超时仅回收本控制器创建的进程树。重复退出请求不重复启动退出流程。普通 npm start 和 pack 继续加载静态页面。具体命令、数据目录和重启边界见 packaging/BUILD.md。

### 0.7.2 初始页面加载中断
复现：初始 loadURL 尚未完成时，同一工作区文档被刷新或后续加载替换，会产生 ERR_ABORTED(-3)；旧启动 catch 将其当作服务失败并停止健康后端。window-loader.cjs 区分此类取消与真实错误，等待受信工作区的替代加载完成；有限超时、主框架真实加载失败和渲染进程崩溃仍报告失败，不吞掉全部错误。导航守卫按 origin 与 pathname 校验工作区文档，哈希路由不变。测试先等待界面就绪，再执行配置后的刷新，避免测试本身中断初始导航。
新增固定 clipboard:copy IPC，用于用户点击代码复制；限制文本最多 300000 字符，返回异步写入结果，不开放任意原生 API。

### 0.7.1 跨目录密钥恢复
旧版迁移遗漏 Local State 中的加密上下文，导致 SQLite 密文在新目录无法解密。credential-vault.cjs 在新目录尚无 Local State 时，于 Electron 初始化前复制历史 os_crypt 偏好；新目录已有上下文时绝不覆盖。对无法解密的连接，用临时用户目录复制旧上下文，启动 credential-recovery-worker.cjs 隔离主进程，经随机私有本机命名管道接收密文并返回恢复值，再用当前上下文加密。明文不写文件、命令行或日志，恢复进程不启动后端和窗口；管道、子进程、临时目录在完成或超时后回收。
单个连接恢复失败不再阻止窗口启动，保留原密文并通过 credential:status 返回无敏感信息的警告。成功替换旧密文时与配置原子保存至 documents.credential_backups，每连接保留最近 3 份。模型设置重新填写并保存后清除该连接警告。旧上下文丢失、密文损坏或更换 Windows 用户等无法恢复时，需重新填写 API Key。
--legacy-user-data-dir 可显式指定迁移来源，回归使用独立临时目录，不隐式访问真实用户目录。

### 0.7.0 窗口与迁移
- BrowserWindow 使用 frame=false 和渡鸦 ICO。WindowControls 在右上角显示按钮，拖动区域与可点击区域分离；侧栏无原生标题栏占位。
- window:action 仅允许 minimize/maximize/hide，hide 调用 setSkipTaskbar(true)+hide；普通原生 close 不被拦截，底部任务栏关闭可退出。
- 托盘左键恢复窗口，右键提供「显示窗口」「失焦时隐藏到托盘」「退出程序」。失焦隐藏默认关闭，主程序与远程桌面在各自的用户数据目录保存开关。开启后切换到其他应用时隐藏窗口；渡鸦内部窗口、原生文件选择器和备份对话框期间保留窗口。二次启动恢复隐藏窗口。
- window:state 发布原生 focus/show/hide/minimize/restore/maximize 状态，前端据此判断已读，不能只依据浏览器可见性。
- 默认启动把旧目录作为 --legacy-data-dir 传入，指定 --user-data-dir 时仅检查该测试/自定义目录内旧库，不导入真实用户数据。
- 迁移保留原始 SQLite、工具、技能、工作区及 credential.bin，以只读源连接和 SQLite backup 保留 WAL 提交内容；完整性检查后暂存资料并最终发布新库。复制失败不发布半库，重试可恢复；新目录已存在资料冲突时停止，不静默合并。
- 图像源 desktop/assets/raven-source.png；界面 PNG 与多尺寸 ICO 由 packaging/build-icons.cjs 从源图缩放和转换。构建启用图标/版本资源编辑，signExecutable=false 只禁用签名。

0.6.0 额外冻结 DDGS 为 backend/search/agent-search.exe，包含 DDGS、primp、lxml；搜索停止时回收该进程树，不依赖标准库工具解释器加载第三方依赖。--check 提供无联网依赖就绪检查。默认只生成目录版，本轮不生成 NSIS 安装包。
0.5.0 PyInstaller 收集 langchain、langchain_core、langgraph、langsmith 的动态模块与必需包元数据；依赖锁定并随独立后端发布。LangChain/LangGraph 在内部后端执行，用户仍无需安装 Python 或手动启动服务；生成工具使用的独立解释器继续只包含标准库。可选 MCP 插件未接入，构建时 fastmcp 未安装的可选模块提示不代表当前模型/工具链路缺失。
当前构建脚本目标 Python 3.12、Windows x64，开发 Node.js 要求 >=22.12。Electron 已锁定验证版本 44.9.1；使用异步 safeStorage 加密 API。已生成 NSIS 安装包和目录版，并对目录版完成模拟模型端到端回归，详见 [验证状态](verification.md)。无代码签名和自动更新配置；正式分发前另行接入。

## 待确认项
干净 Windows 安装验收及签名。
- 账户管理的「强制内容校验」由管理员逐账号设置。旧账号未保存开关时，管理员关闭，普通账号开启。开关从下一轮请求生效。主机通过 `RAVEN_MODERATION_URL` 指定完整的兼容 Moderations 接口地址，按需用 `RAVEN_MODERATION_KEY` 设置独立密钥，用 `RAVEN_MODERATION_MODEL` 设置分类模型。开启的账号会向此接口提交待校验的聊天和附件数据。接口缺失、超时或返回无效判断时，暂停受保护的回复并提示重试。
