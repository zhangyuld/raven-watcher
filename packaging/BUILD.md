# Windows 构建命令

## 账户版本使用说明（2026-11-04）
更新服务后先打开桌面端，为默认账户ravenAdmin设置密码；程序先备份原数据库和业务文件再认领。新账户由桌面管理员在通用设置→账户管理创建，手机使用用户名+对应账户密码登录，原“独立访问密码”不再作为新版登录凭据。端口、域名与Cloudflare配置无需因此改变，24小时会话/SSE开关继续有效；账户功能只更新桌面服务与网页，不要求重新构建APK。新账户实际数据在用户数据目录accounts/<ID>/，主账户保留原数据根目录。


## Android 原生与网页兼容 APK
2026-11-04：APK更多→修改服务地址中新增“使用SSE”，默认关闭。固定域名可开启SSE，Quick Tunnel保持关闭使用长轮询；保存后重新连接，设置仅保存在当前手机。需覆盖安装本轮新APK并使用本轮构建后的网页资源。两种后端接口同时支持；普通浏览器/旧APK仍默认长轮询，开关不控制桌面端。协议验证使用 `npm run test:sse` 和 `npm run test:remote`。
新增独立命令 `npm run android:check`、`android:licenses`、`android:sdk`、`test:android` 和 `android:build`。首次配置 JDK17 / SDK35 并审阅 SDK 许可后，android:build 编译及执行 Android Lint，成功产物为 `release/android/Raven-Watcher-<版本>-native-debug.apk`。APK 构建不携带模型密钥或数据库。使用当前电脑的浏览器访问地址登录，异网仍需 cloudflared；地址变化可在 APK 内修改。详见 [Android 模块与安装说明](../mdSpace/mobile-android.md)。

在项目根目录运行命令。Go 分支的 `npm run dev`、`npm run pack` 和 `npm run dist` 均使用 Wails。

## 通过整站备份迁移数据

普通 `pack` 和 `dist` 生成应用包。迁移数据时在来源主机以管理员身份打开「设置 → 通用 → 数据备份」，导出加密的 `.raven`，再在目标主机安装普通包并登录管理员，导入备份。Go 分支已移除带数据构建命令。

Go 和 Electron 可以交叉导入整站 `.raven` 文件，两端都支持整站恢复和按模块恢复。 [导出与恢复流程](#管理员整站备份与迁移)

## 手机浏览器与Cloudflare Tunnel（2026-11-04更新）

以下浏览器入口说明适用于迁移期间的旧版主机。手机端读取 frontend/dist，修改页面后需重新构建并刷新。安装版使用随包前端资源。

在桌面“设置 → 通用设置 → 浏览器与手机访问”开启入口，默认端口8765，设置6–12个字符的独立访问密码并保存；数字、大小写字母及常用符号均可，不要求混合。已有旧长密码仍可登录，修改时应用新规则。确认显示“正在监听 http://127.0.0.1:8765”；端口占用会显示错误，可更换后重试。该入口只监听本机回环，内网手机也通过Tunnel的HTTPS地址访问；不会将内部动态端口或启动令牌提供给浏览器。

### 无域名访问：Quick Tunnel

安装 cloudflared 并加入 PATH。Quick Tunnel 无需 Cloudflare 账户登录或隧道凭据。先启动渡鸦，启用“浏览器与手机访问”并设置密码，再从项目根目录执行：

```powershell
npm run tunnel:quick
# 自定义入口端口或cloudflared没有加入PATH时
node .\tunnel\start-quick.mjs --port 8765 --cloudflared "D:/Applications/cloudflared.exe"
# 只检查可执行文件和本机入口，不创建公网Tunnel
node .\tunnel\start-quick.mjs --check
```

PowerShell下自定义参数使用上方node命令直接传入，避免npm包装脚本吞掉双横线参数。启动脚本tunnel/start-quick.mjs默认读取%APPDATA%/Raven-Watcher/remote-access.json中的端口，未配置时使用8765；自定义数据目录使用--port。启动前检查本机渡鸦入口，避免转发错误服务。显式使用tunnel/quick.yml，仅含url，不读取项目里的固定Tunnel凭据，也不执行登录或修改DNS。电脑退出脚本时回收其创建的cloudflared进程。

手机打开cloudflared终端打印的随机https://…trycloudflare.com地址，并输入渡鸦访问密码。地址由 Cloudflare 临时分配，每次重启可能改变，停止cloudflared后失效。也可直接使用下面的命令；如果默认.cloudflared目录已有命名Tunnel配置，优先用上方脚本显式隔离配置：

```powershell
cloudflared tunnel --url http://127.0.0.1:8765
```

Quick Tunnel不支持SSE，因此普通浏览器默认使用JSON长轮询，APK连接Quick Tunnel时应关闭地址页的SSE开关：仅当前任务输出期间等待增量快照，完成、停止或断线后结束当前读取；页面闲置不轮询。桌面继续使用SSE，不增加模型调用和token消耗。手机通过聊天顶部按钮手动刷新、切换聊天或重载网页时恢复已有记录/任务；返回前台不自动刷新历史，正在输出的任务继续更新，模型任务本身不因手机断线取消。

### 固定域名访问

1. 在主机开启「浏览器与手机访问」，确认本机入口正常。
2. 在 Cloudflare 创建由你管理的隧道，将运行凭据存至 `tunnel/credentials/tunnel.json`。复制 `tunnel/config.example.yml` 为 `tunnel/config.yml`，填写自己的隧道 ID、域名和本机服务端口。
3. 将所选域名的 DNS 路由关联到该隧道，验证配置后启动。客户端填写你配置的 HTTPS 地址。

```powershell
cloudflared tunnel --config .\tunnel\config.yml ingress validate
cloudflared tunnel --config .\tunnel\config.yml run
```

账户证书和隧道凭据仅用于本机配置。请按 Cloudflare 控制台显示的信息配置 DNS、证书和凭据。

## 首次准备

Wails 开发环境需要 Windows x64、Node.js ≥ 22.12 和 Go ≥ 1.25。首次启动会准备 CPython 3.12 x64 和锁定的 Python 依赖。

```powershell
npm ci --include=dev
```

### 工具依赖
内置工具的固定依赖见 backend/requirements-tools.txt，已包含在 requirements-lock.txt 中。主机安装包保留后端源码、工具脚本、技能和内置知识。首次启动查找可用的 CPython 3.12 x64。缺失时自动下载固定版本的 Windows x64 便携 Python，校验 SHA-256 后解压到渡鸦用户数据目录。应用使用 `python.exe -m ensurepip` 在专用虚拟环境内准备 pip，再以 `python.exe -m pip` 安装锁定依赖及完整 Jieba。首次准备需要可访问的下载源和 pip 源，失败时可重试或退出。验证成功后，后续启动和搜索可离线复用此环境，生成工具仍通过 `-I -S` 隔离第三方库。原始 tools.json 和重复搜索、时间脚本沿用既有打包筛选规则。

## 直接运行 Wails 开发版

在项目根目录执行以下命令。Go 已加入 PATH 时可省略第一行。

```powershell
$env:RAVEN_GO_EXE = 'D:/Application/Go/bin/go.exe'
npm run dev
```

脚本先运行 `go mod tidy`，再编译 Vue 和 Go，准备项目资源并通过系统 WebView2 开启窗口。Go 优先使用已有的本地缓存。未显式配置 `GOPROXY` 时，模块缓存缺失会尝试 Go 官方代理，超时后尝试备用代理。开发版、目录版和安装版共用 `%APPDATA%\Raven-Watcher\Raven-Watcher-Host`。重复启动会唤回已有主机窗口。首次打开时为 `ravenAdmin` 设置密码，可继续添加本地账户。账户拥有独立的 Python 服务、会话数据和模型密钥。

`npm start` 使用同一路径。开发窗口通过本机 `127.0.0.1:5174` 加载 Vite 资源，保存 Vue 或 SCSS 可热更新。修改 Go、Python 或 Wails 初始化界面后，从托盘退出，再运行 `npm run dev`。`npm run dev:frontend` 可用于只看页面样式，此模式缺少桌面桥接。关闭窗口或按 Alt+F4 会隐藏到托盘，后台任务和下载网关继续运行。左键点击托盘图标可恢复窗口，右键选择「退出程序」会关闭主机及其后台服务。

当前 Wails 开发版支持本地登录、模型配置、聊天和 Windows 桌面通知。管理员可在「浏览器与手机访问」启用 Go 网关。网关默认关闭，启用后只监听 `127.0.0.1`，使用各自的主机账户登录。远程任务通知、远程账户管理和旧版密钥恢复仍在迁移。

## 生成 Wails 主机目录和安装包

```powershell
npm run pack
npm run dist
```

`pack` 在 `release/wails-host/<版本>/win-unpacked/` 生成 `Raven-Watcher-Host.exe` 和 `resources/`。该目录版可直接运行，用于构建验证。

`dist` 在 `release/wails-host/<版本>/` 生成 `Raven-Watcher-Host-<版本>-x64-Setup.exe`。构建前优先检查 `RAVEN_MAKENSIS_EXE`、系统安装和 PATH。缺少 NSIS 时首次联网下载固定版本的官方便携 ZIP，校验 SHA-256 后存入 `.cache/nsis/` 供后续复用。离线构建可使用已有缓存，或用 `RAVEN_MAKENSIS_EXE` 指定本机编译器。向导默认安装到 `%LOCALAPPDATA%\Programs\Raven-Watcher-Host`，允许选择其他目录，结束页可启动主机。安装文件与业务数据分开，卸载只移除程序文件和快捷方式。

主机包包含 `resources/backend/app/` 下的后端源码。主机首次运行时根据锁定清单准备独立的 Python 环境，后续启动复用该环境。工具和技能可在安装目录的 `resources/tools/` 和 `resources/skills/` 中编辑，覆盖安装会保留已有文件。需要纳入整站备份的个人工具和技能应放在账户数据目录。管理员的个人知识库和导入资料保存在账户数据目录或独立备份中。

## 知识库构建资源
系统内置资料维护在项目 knowledge/builtin/，可使用任意子目录。npm run pack / npm run dist 根据 host-resources.json 打包到 resources/knowledge/builtin。安装版和开发版都在首次运行将随包资料同步到当前数据目录 knowledge/system，用户自定义根目录为 knowledge/user，自建库有稳定 ID 子目录；路径在知识库设置显示并可打开。两类目录及其子目录都自动扫描，用户可直接放入文件；应用升级保留用户添加、编辑或删除的系统目录文件。开发时修改 knowledge/builtin 同样参与同步，无需构建包。

首次准备需重新运行上方锁定依赖安装命令，新增 openpyxl/xlrd/defusedxml/et-xmlfile；冻结脚本收集 XLSX/XLS 解析依赖。向量不随包分发，用户配置并授权自己的 Embedding 后建立本地索引；更换模型后手动点击更新全部知识库。扫描错误和批次结果在知识库页面查看。


运行 `npm run pack` 或 `npm run dist` 构建主机后，`npm run test:packaged-backend` 验证首次依赖安装、离线复用和随包资源。测试使用内置四格式样例及模拟 Embedding/模型验证索引、原文预览与检索引用。可通过 `RAVEN_PACKAGED_RESOURCES` 指向待测的 resources。

## 验证

```powershell
npm run test:wails-host
npm run test:wails-remote
npm run test:remote-navigation
npm run test:sse
npm run test:packaged-backend
```

主机测试在独立目录准备 Python 环境，验证登录、聊天、账户隔离、网关、密钥迁移和回滚。远程端回归验证地址预检、Cookie 隔离和代理响应。后端包验证默认读取普通主机包的资源目录。

## 管理员整站备份与迁移

在桌面端用管理员账号登录，进入「设置 → 通用设置 → 数据备份」。导出会生成密码加密的 `Raven-Watcher-yyyyMMddHHmm.raven` 文件，时间按本机计算。文件包含所有已注册账号及其业务数据库、模型密钥、附件、知识库、技能、工具和工作区。

Electron 和 Go 可以交叉导入整站 `.raven` 文件。在目标设备用管理员账号选择文件并输入备份密码，核对来源版本、时间和账号后选择恢复方式。

- 整站恢复会覆盖本机全部账号和业务数据，完成后使用备份中的账号重新登录。
- 按模块恢复需要选择来源账号和已初始化的目标账号。覆盖所选模块，保留目标账号、登录凭据和未选数据。需要时先登录目标账号初始化。

恢复前会保留回滚副本。模型密钥在目标设备重新加密。

## 仅备份 SQLite 数据库并跨设备恢复

在项目根目录打开 PowerShell，使用项目的 Python 环境。以下以默认账户为例，子账户应将数据库路径改为其 `accounts/<账户ID>/raven-watcher.sqlite3`。

### 生成数据库备份

```powershell
$DbPath = "$env:APPDATA/Raven-Watcher/Raven-Watcher-Host/raven-watcher.sqlite3"
$BackupPath = Join-Path $PWD "raven-$(Get-Date -Format yyyyMMddHH).sqlite3"
if (Test-Path -LiteralPath $BackupPath) { throw '本分钟的备份文件已存在，请另选文件名。' }
.\.venv\Scripts\python.exe -c "import sqlite3,sys; from pathlib import Path; src=sqlite3.connect(Path(sys.argv[1]).resolve().as_uri()+'?mode=ro',uri=True); dst=sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close(); src.close(); print(sys.argv[2])" "$DbPath" "$BackupPath"
```

备份包含 WAL 中已提交的数据。将生成的 SQLite 文件复制到目标设备。

### 覆盖恢复

先正常退出目标设备的渡鸦（含托盘进程），将 `$BackupPath` 改为复制过来的文件。命令校验备份，给已有目标库生成回滚副本，再整库覆盖。目标数据库必须已存在。

```powershell
$DbPath = "$env:APPDATA/Raven-Watcher/Raven-Watcher-Host/raven-watcher.sqlite3"
$BackupPath = "D:\Backups\raven-20261109-103000.sqlite3"
$RollbackPath = "$DbPath.before-restore-$(Get-Date -Format yyyyMMdd-HHmm).bak"
.\.venv\Scripts\python.exe -c "import sqlite3,sys; from pathlib import Path; paths=[Path(p).resolve() for p in sys.argv[1:]]; assert len(set(paths))==3 and not paths[2].exists(), 'Use distinct paths and a new rollback file'; src=sqlite3.connect(paths[0].as_uri()+'?mode=ro',uri=True); assert src.execute('PRAGMA integrity_check').fetchall()==[('ok',)], 'Backup integrity check failed'; assert src.execute('SELECT count(*) FROM sqlite_master WHERE type=? AND name IN (?,?,?)',('table','documents','conversations','messages')).fetchone()[0]==3, 'Not a Raven database'; dst=sqlite3.connect(paths[1].as_uri()+'?mode=rw',uri=True); rollback=sqlite3.connect(paths[2]); dst.backup(rollback); rollback.close(); src.backup(dst); dst.close(); src.close(); print('Rollback:',paths[2])" "$BackupPath" "$DbPath" "$RollbackPath"
```

数据库备份可迁移聊天记录、人格等库内设置。附件、知识库原文件及登录账户配置需要单独迁移。跨设备恢复后，模型密钥可能需要重新填写。
## 渡鸦远程桌面

### Go + Wails 远程版

在 Windows x64 构建机准备 Go 1.25 或更新版本及项目所需的 Node.js/npm。运行 `npm run dist:remote-wails` 会构建并嵌入 Vue 前端，将独立 EXE 输出到 `release/wails-remote/<版本>/`。也可以用 `npm run dev:remote-wails` 构建后直接启动。Go 可执行文件支持通过 `RAVEN_GO_EXE` 指定绝对路径。首次构建需要联网拉取 Go 模块。

远程版双击 EXE 即可打开，使用系统 WebView2，缺少时由 Wails 引导安装。客户端数据保存在 `%APPDATA%\Raven-Watcher\Raven-Watcher-Remote`。客户端填写渡鸦主机的 HTTPS 根地址，旧版主机可通过地址页的「在浏览器中打开」访问。

| 命令 | 用途 |
| --- | --- |
| `npm run dev:remote-desktop` | 在开发机运行 Wails 客户端 |
| `npm run pack:remote-desktop` | 生成 `release/wails-remote/<版本>/` 内的 Wails EXE |
| `npm run dist:remote-desktop` | 生成相同的 Windows x64 独立 EXE |

任务完成、失败和等待审批通过 Windows 桌面通知投递。点击通知可打开当前会话对应的对话。

### 从客户端下载页发布安装包与功能介绍

主机管理员在「设置 → 通用 → 安装包发布」填写名称、选择适用平台，版本号可留空。「开放下载」需选择 Windows EXE 或 Android APK，选好文件即可保存草稿。「仅展示」可只填写功能介绍，也可以选填或替换安装包留作后台管理。保存草稿后点击发布。访客可通过登录页下方的链接在新标签页打开 `/download`，无需登录。

管理列表按排序值升序排列。新增条目的默认排序为当前配置条数加一，相同排序值保持原有顺序。公开下载页使用已发布的排序值，点击「更新发布」后生效。

开放下载的项目会显示下载按钮和 SHA-256 校验值。填写主机远程入口的 HTTPS 站点地址后，管理员可以复制下载直链。更换安装包要重新发布才会生效。条目下架或改为「仅展示」并重新发布后，原下载直链失效。仅展示条目的公开接口只返回展示信息。切回「开放下载」并重新发布时，可复用后台保留的安装包。

Go 版安装包副本保存在 `%APPDATA%\Raven-Watcher\Raven-Watcher-Host\client-downloads`，与账号数据和迁移备份分开。务必选择普通构建产物，带个人数据和模型密钥的迁移包留作自用。通过主机域名分享时，需要保持 Go 主机的远程访问服务和对应通道运行。
