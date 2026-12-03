# Windows 构建命令

## 账户版本使用说明（2026-11-04）
更新服务后先打开桌面端，为默认账户ravenAdmin设置密码；程序先备份原数据库和业务文件再认领。新账户由桌面管理员在通用设置→账户管理创建，手机使用用户名+对应账户密码登录，原“独立访问密码”不再作为新版登录凭据。端口、域名与Cloudflare配置无需因此改变，24小时会话/SSE开关继续有效；账户功能只更新桌面服务与网页，不要求重新构建APK。新账户实际数据在用户数据目录accounts/<ID>/，主账户保留原数据根目录。


## Android 原生与网页兼容 APK
2026-11-04：APK更多→修改服务地址中新增“使用SSE”，默认关闭。固定域名可开启SSE，Quick Tunnel保持关闭使用长轮询；保存后重新连接，设置仅保存在当前手机。需覆盖安装本轮新APK并使用本轮构建后的网页资源。两种后端接口同时支持；普通浏览器/旧APK仍默认长轮询，开关不控制桌面端。协议专项：`npm run test:sse`、`npm run test:mobile:sse`和既有`npm run test:mobile`。
新增独立命令 `npm run android:check`、`android:licenses`、`android:sdk`、`test:android` 和 `android:build`。首次配置 JDK17 / SDK35 并审阅 SDK 许可后，android:build 编译及执行 Android Lint，成功产物为 `release/android/Raven-Watcher-<版本>-native-debug.apk`；不重打 Electron、不携带模型密钥/数据库。使用当前电脑的浏览器访问地址登录，异网仍需 cloudflared；地址变化可在 APK 内修改。详见 [Android 模块与安装说明](../mdSpace/mobile-android.md)。

在项目根目录运行命令。日常开发使用 `npm run dev`；需要交付可启动目录时使用 `npm run pack`，不默认生成安装包。

## 数据迁移

使用普通 `npm run pack` 或 `npm run dist` 交付应用。数据迁移通过管理员的加密备份文件完成。 [导出与恢复流程](#管理员整站备份与迁移)

## 手机浏览器与Cloudflare Tunnel（2026-11-04更新）

本轮新增可选浏览器入口，不需要另外启动Python服务。开发时先执行 `npm run build:frontend`，再正常 `npm run dev` 或 `npm start`；桌面继续使用原Vite热更新，手机入口读取frontend/dist，修改手机页面后需再次构建并刷新。安装版直接使用随包前端资源，不依赖开发工具。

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

PowerShell下自定义参数使用上方node命令直接传入，避免npm包装脚本吞掉双横线参数。启动脚本tunnel/start-quick.mjs默认读取%APPDATA%/Raven-Watcher/Raven-Watcher-electron/remote-access.json中的端口，未配置时使用8765；自定义数据目录使用--port。启动前检查本机渡鸦入口，避免转发错误服务。显式使用tunnel/quick.yml，仅含url，不读取项目里的固定Tunnel凭据，也不执行登录或修改DNS。电脑退出脚本时回收其创建的cloudflared进程。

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

开发环境：Windows x64、Node.js ≥ 22.12、uv 与 Python 3.12。

```powershell
npm ci --include=dev
Test-Path .\node_modules\electron\dist\electron.exe
uv venv .venv --python 3.12
uv pip install --python .venv/Scripts/python.exe -r backend/requirements-lock.txt
```

### Electron 运行时缺失排查

首次在新电脑启动或打包前，确认上面的 `Test-Path` 返回 `True`。主程序与远程桌面的打包配置均从项目的 `node_modules\electron\dist` 读取 Windows Electron 运行时。若提示 `The specified electronDist does not exist`，在项目根目录执行：

```powershell
# 清除当前 PowerShell 会话的 Electron 运行时路径覆盖
Remove-Item Env:ELECTRON_OVERRIDE_DIST_PATH -ErrorAction SilentlyContinue
node .\node_modules\electron\install.js
Test-Path .\node_modules\electron\dist\electron.exe
```

如果找不到 `install.js`，先运行 `npm ci --include=dev`。如果安装脚本报错，查看首次出现的下载或解压错误。检查返回 `True` 后，再执行 `npm run dev` 或重试原打包命令。

### 工具依赖
内置工具的固定依赖见backend/requirements-tools.txt，已包含在requirements-lock.txt中；已有环境可执行`uv pip install --python .venv/Scripts/python.exe -r backend/requirements-lock.txt`补齐。工具运行时不会自动安装依赖。build:backend通过stage-tool-deps.py检查版本并暂存到packaging/resources/tool-deps，构建资源映射到tools/pydeps，无需依赖venv内的pip。生成候选继续使用独立标准库解释器。原始tools.json和重复搜索/时间脚本不参与打包注册。

## 直接运行开发版（Vite 热更新＋Electron）

先从托盘退出正在运行的同数据目录实例，再在项目根目录执行：

```powershell
npm run dev
```

脚本在 127.0.0.1 启动 Vite，等待监听就绪后打开 Electron；Electron 自动启动 .venv 中的 Python 后端并恢复已存密钥。无需预构建前端、冻结后端或生成 win-unpacked，不需要手动分别启动服务。开发数据仍使用 %APPDATA%/Raven-Watcher/Raven-Watcher-electron，与现有应用一致。

- Vue 组件、样式与前端模块由 Vite 热更新；依赖传播需要时会自动整页刷新。热更新不替代类型检查，可另运行 npm run typecheck。
- desktop 下 .cjs/.mjs/.js、backend/app 下 .py 与 tools 下 .py/.json 保存后，合并 350ms 内的变更，退出旧 Electron/后端后重新启动。当前生成与索引任务会中断，已保存数据保留。
- 修改开发启动脚本、Vite 配置、依赖或虚拟环境后，建议 Ctrl+C 再重新运行。npm run dev:frontend 仅启动 Vite，普通浏览器不具备 Electron 安全桥，不能代替完整桌面启动。
- 终端 Ctrl+C、托盘退出或开发父进程断开会清理 Electron、后端、Vite 和监听器。右上角关闭按钮仍仅隐藏到托盘。
- 可用 npm run dev -- --user-data-dir=D:/Temp/raven-development 指定独立调试数据目录；默认不会隔离现有数据。

需要快速打开已构建页面时：

```powershell
npm start
```

该方式不启动 Vite，读取 frontend/dist。前端改动后先 npm run build:frontend；后端或 Electron 改动后完全退出再启动。

## 生成 win-unpacked（默认交付方式）

```powershell
npm run pack
```

输出：`release/<package.json 中的版本号>/win-unpacked/`。双击其中的 `Raven-Watcher.exe` 使用，必须保留完整目录，不能单独复制该文件。该命令构建前端、独立后端、DDGS 搜索子进程与标准库工具解释器，然后生成 Windows x64 目录版。

## 按需生成安装包

```powershell
npm run dist
```

主程序安装完成后，安装目录内的 `Uninstall.exe` 可直接启动卸载。卸载会保留应用数据目录里的账号、聊天记录和知识库。

输出：`release/<版本号>/Raven-Watcher-<版本号>-x64-Setup.exe`，同时生成目录版。只有明确需要安装程序时执行，不作为每轮开发的默认步骤。

构建工具下载需要镜像时，可在当前 PowerShell 会话设置：

```powershell
$env:ELECTRON_BUILDER_BINARIES_MIRROR='https://npmmirror.com/mirrors/electron-builder-binaries/'
```

## 知识库构建资源
系统内置资料维护在项目 knowledge/builtin/，可使用任意子目录。npm run pack / npm run dist 会经 extraResources 原样打包到 resources/knowledge/builtin；不打包用户文档、数据库、密钥或向量索引。安装版和开发版都在首次运行将随包资料同步到当前数据目录 knowledge/system，用户自定义根目录为 knowledge/user，自建库有稳定 ID 子目录；路径在知识库设置显示并可打开。两类目录及其子目录都自动扫描，用户可直接放入文件；应用升级保留用户添加、编辑或删除的系统目录文件。开发时修改 knowledge/builtin 同样参与同步，无需构建包。
2026-10-30：npm run dev 和源码Electron启动会显式传--development；项目knowledge/user也会递归同步到当前数据目录knowledge/user，支持同名内容更新和缺失副本恢复。本地独立修改会保留并提示冲突；项目源删除不反向删除用户文件。安装版不传此标记，extraResources继续只包含knowledge/builtin，项目knowledge/user不会打包。已运行旧开发进程且未启用自动重启时，重启开发进程后生效。

首次准备需重新运行上方锁定依赖安装命令，新增 openpyxl/xlrd/defusedxml/et-xmlfile；冻结脚本收集 XLSX/XLS 解析依赖。向量不随包分发，用户配置并授权自己的 Embedding 后建立本地索引；更换模型后手动点击更新全部知识库。扫描错误和批次结果在知识库页面查看。

新增验证命令：npm run test:knowledge-folders（隔离资料目录、实际文件与模拟在线向量服务）。本次仅修改打包配置并做源码测试，未重新输出 win-unpacked 或安装包；发布时再运行 npm run pack，输出位置保持 release/<版本号>/win-unpacked。

0.8.0 后端构建收集 sqlite_vec 扩展、jieba 词典、LangChain 分段与 PDF/DOCX/上传依赖。npm run build:backend 可单独验证冻结资源，不生成 Electron 发布目录。test:packaged-backend 用内置四格式样例及模拟 Embedding/模型验证索引、原文预览与检索引用。

## 验证

```powershell
npm run test:backend
npm run test:development
npm run test:packaged-backend
$env:AGENT_PACKAGED_APP='<本机目录>/release/<版本号>/win-unpacked/Raven-Watcher.exe'
npm run test:desktop
npm run test:credentials
npm run test:markdown
npm run test:window-load
npm run test:knowledge
```

替换最后一条路径中的项目位置和版本号。测试使用独立临时数据目录。目录版验证不能替代干净机器安装/卸载验收；当前未配置代码签名。实际百度/Bing 页面及 DDGS 上游可用性另行联网验证，模拟回归不代表搜索服务一直可用。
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
$DbPath = "$env:APPDATA/Raven-Watcher/Raven-Watcher-electron/raven-watcher.sqlite3"
$BackupPath = Join-Path $PWD "raven-$(Get-Date -Format yyyyMMddHH).sqlite3"
if (Test-Path -LiteralPath $BackupPath) { throw '本分钟的备份文件已存在，请另选文件名。' }
.\.venv\Scripts\python.exe -c "import sqlite3,sys; from pathlib import Path; src=sqlite3.connect(Path(sys.argv[1]).resolve().as_uri()+'?mode=ro',uri=True); dst=sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close(); src.close(); print(sys.argv[2])" "$DbPath" "$BackupPath"
```

备份包含 WAL 中已提交的数据。将生成的 SQLite 文件复制到目标设备。

### 覆盖恢复

先正常退出目标设备的渡鸦（含托盘进程），将 `$BackupPath` 改为复制过来的文件。命令校验备份，给已有目标库生成回滚副本，再整库覆盖。目标数据库必须已存在。

```powershell
$DbPath = "$env:APPDATA/Raven-Watcher/Raven-Watcher-electron/raven-watcher.sqlite3"
$BackupPath = "D:\Backups\raven-20261109-103000.sqlite3"
$RollbackPath = "$DbPath.before-restore-$(Get-Date -Format yyyyMMdd-HHmm).bak"
.\.venv\Scripts\python.exe -c "import sqlite3,sys; from pathlib import Path; paths=[Path(p).resolve() for p in sys.argv[1:]]; assert len(set(paths))==3 and not paths[2].exists(), 'Use distinct paths and a new rollback file'; src=sqlite3.connect(paths[0].as_uri()+'?mode=ro',uri=True); assert src.execute('PRAGMA integrity_check').fetchall()==[('ok',)], 'Backup integrity check failed'; assert src.execute('SELECT count(*) FROM sqlite_master WHERE type=? AND name IN (?,?,?)',('table','documents','conversations','messages')).fetchone()[0]==3, 'Not a Raven database'; dst=sqlite3.connect(paths[1].as_uri()+'?mode=rw',uri=True); rollback=sqlite3.connect(paths[2]); dst.backup(rollback); rollback.close(); src.backup(dst); dst.close(); src.close(); print('Rollback:',paths[2])" "$BackupPath" "$DbPath" "$RollbackPath"
```

数据库备份可迁移聊天记录、人格等库内设置。附件、知识库原文件及登录账户配置需要单独迁移。跨设备恢复后，模型密钥可能需要重新填写。
## 渡鸦远程桌面

远程桌面的「知识与记忆」提供长期记忆和知识图谱管理。账号可管理自己的事实、候选和图谱关系。导入、提取任务和维护工具通过主机界面使用。

主机端使用本仓库版本构建前端并重启渡鸦，打开「浏览器与手机访问」，继续使用现有的 HTTPS 域名。远程客户端首次启动时填写该域名，再用渡鸦账号登录。对话侧栏底部的「更多」菜单提供修改服务地址、重新连接和退出登录。窗口右上角关闭按钮会隐藏到系统托盘。从托盘菜单可显示窗口或退出程序。

| 命令 | 用途 |
| --- | --- |
| `npm run dev:remote-desktop` | 在开发机运行客户端 |
| `npm run pack:remote-desktop` | 生成 `release/remote/<版本>/win-unpacked` |
| `npm run dist:remote-desktop` | 生成 Windows x64 安装包 |

一个安装包提供两种界面模式，可在客户端的「服务地址」切换。「本地界面」为默认模式，三条远程桌面命令均先构建本地前端，目录版和安装包均包含同一份 Vue 资源。主机需提供兼容的远程 API，版本不兼容时可选「网页兼容模式」直接加载主机网页。切换模式保留同一 HTTPS 主机的登录会话。本地界面升级时需更新客户端，网页兼容界面随主机前端更新。

安装版在安装目录生成 `Uninstall.exe`，双击可直接卸载远程客户端。便携版可在退出客户端后删除整个目录。

远程包包含桌宠依赖。打包时默认从 npm 下载 dsh-pet 0.4.7。离线构建可将 `RAVEN_PET_PACKAGE_DIR` 指向已安装该版本的 `node_modules` 目录。桌宠在访问电脑的设置中启停，使用本机配置，同步当前登录账号的任务状态。
### 从客户端下载页发布安装包与功能介绍

主机管理员在「设置 → 通用 → 安装包发布」填写名称、选择适用平台，版本号可留空。「开放下载」需提供普通 Windows 安装包或 Android APK。「仅展示」可只填写功能介绍，也可以选填或替换安装包留作后台管理。保存草稿后点击发布。访客可通过登录页下方的链接在新标签页打开 `/download`，无需登录。

开放下载的项目会显示下载按钮和 SHA-256 校验值。填写主机远程入口的 HTTPS 站点地址后，管理员可以复制下载直链。更换安装包要重新发布才会生效。条目下架或改为「仅展示」并重新发布后，原下载直链失效。仅展示条目的公开接口只返回展示信息。切回「开放下载」并重新发布时，可复用后台保留的安装包。

安装包副本保存在主机用户目录的 `client-downloads/`，与账号数据和迁移备份分开。务必选择普通构建产物，带个人数据和模型密钥的迁移包留作自用。通过主机域名分享时，需要保持主程序的远程访问服务和对应通道运行。
