# 渡鸦 Raven-Watcher

> 巡阅万千世界，维系诸界秩序。

## 说明

渡鸦是面向个人日常使用的 Agent 应用，通过 OpenAI 兼容协议连接在线模型，结合工具、技能、个人知识库、长期记忆与知识图谱完成对话和任务。

桌面端由 Electron 托管前端、Python 后端及本地数据；手机浏览器和 Android APK 访问同一台电脑提供的服务。当前版本为 **0.8.0**，版本与可用命令以 [package.json](package.json) 为准。本文对应2026-11-04的源码状态。

### 主要功能

- **聊天与任务**：流式正文、折叠思考和执行记录、Markdown预览、停止、重试、编辑重发、对话置顶/重命名/删除、分页历史和独立草稿。
- **模型连接**：保存多个连接方案，连接测试、模型目录分组、对话内切换模型；人格、讨论调度和Embedding可分别配置连接/模型。
- **人格与讨论**：内置希灵使徒风格模板，维护多个人格；同一对话最多三个人格，按上下文自动讨论并保留发言记录。
- **工具与技能**：Python工具、内置工具启停、可复用任务流程及skills；通过＋多选或在消息中输入 `$关键词` 选择能力。
- **联网检索**：DDGS、百度/Bing搜索与回退、网页读取；参考来源默认折叠，可主动查看。
- **知识库 RAG**：系统内置/用户自定义目录、递归扫描、文件导入、关键词与向量混合检索、引用与索引维护；更换Embedding后手动重建索引。
- **长期记忆与图谱**：跨会话人格记忆、后台提取、自动入库或候选审核、来源追溯、评分与维护、记忆导出恢复、图谱实体/关系编辑及交互绘图。
- **附件与界面**：图片和文档附件选择/粘贴、预览与下载；浅色/深色主题、桌面与手机响应式布局。
- **远程访问**：手机浏览器、Android APK 和独立 Windows 远程桌面使用渡鸦账号连接主机，支持 Cloudflare Tunnel 固定域名或临时地址。

完整行为与边界见 [需求基线](mdSpace/requirements.md) 和各模块文档。

## 布局/结构

### 技术栈

| 层级 | 技术与职责 |
| --- | --- |
| Agent编排 | LangChain + LangGraph，组织模型、消息、工具与任务流程 |
| 后端 | Python 3.12、FastAPI、SQLite及本地文件存储 |
| 前端 | Vue 3、TypeScript、Element Plus、Pinia、Vue Router、Vite、SCSS |
| Windows桌面 | Electron，管理窗口、托盘、模型密钥与Python进程 |
| 手机访问 | 同一Vue前端、Node回环访问网关、Cloudflare Tunnel |
| Android 安装端 | Kotlin + Jetpack Compose 原生聊天，保留 Java WebView 兼容模式。最低 Android 7.0（API 24） |

### 目录

```text
agent-edit/
├── frontend/                 # Vue页面、组件、业务API、状态和样式
│   └── src/
│       ├── api/              # 按业务域封装接口与桌面/浏览器适配
│       ├── assets/           # 品牌等静态资源
│       ├── components/       # 已复用的应用业务组件
│       ├── hooks/            # 组合式逻辑
│       ├── http/             # 请求、流式传输与异常适配
│       ├── layout/           # 应用壳、侧栏与手机布局
│       ├── plugins/          # Vue插件装配
│       ├── router/           # 路由与导航约束
│       ├── stores/           # Pinia业务状态和草稿
│       ├── styles/           # 全局主题与响应式样式
│       ├── types/            # 业务类型契约
│       └── views/            # 聊天、设置、知识库、记忆/图谱等页面
├── backend/
│   ├── app/                  # FastAPI、Agent及业务模块
│   ├── tests/                # 后端回归
│   └── requirements-lock.txt # 已锁定Python依赖
├── desktop/                  # Electron主进程、IPC、密钥、托盘和访问网关
├── android/                  # Android 原生与网页兼容客户端
├── tools/                    # Python工具、运行器与工具目录
├── skills/                   # 随应用提供的技能
├── knowledge/
│   ├── builtin/              # 可随应用分发的内置知识文档
│   └── user/                 # 开发环境个人知识文档源
├── tunnel/                   # cloudflared配置与Quick Tunnel启动入口
├── packaging/                # 开发启动、构建、迁移及界面回归脚本
├── mdSpace/                  # 架构、需求、模块设计及验证记录
├── release/                  # 生成的桌面目录版、安装包、APK（不提交）
└── package.json              # 前端/桌面依赖及统一命令入口
```

## 说明示意图

```text
Windows桌面 → Vue界面 → 本机FastAPI → LangGraph / LangChain → 在线模型与工具
                             ↓
                        SQLite / 业务文件
                             ↑
手机浏览器 / APK → Cloudflare Tunnel → 本机访问网关 127.0.0.1:8765
```

手机和远程桌面读取各自账号在主机的数据。主程序使用 SSE，浏览器和远程桌面默认使用轮询，Android APK 可在地址设置中开启 SSE。

## 交互

### 首次准备

当前开发与Windows构建以 **Windows x64、Node.js ≥ 22.12、Python 3.12、uv** 为基础。从项目根目录执行：

```powershell
npm ci --include=dev
Test-Path .\node_modules\electron\dist\electron.exe
uv venv .venv --python 3.12
uv pip install --python .venv/Scripts/python.exe -r backend/requirements-lock.txt
```

首次启动或打包前，确认 Electron 运行时检查返回 `True`。若返回 `False`，按 [Electron 运行时缺失排查](packaging/BUILD.md#electron-运行时缺失排查) 补装。

### 开发启动

```powershell
npm run dev
```

该命令联动启动Vite与Electron，Electron自动管理Python后端；前端热更新，后端/桌面代码变更按开发脚本重启。无需每次构建目录版。开发模式默认仍使用现有用户数据，启动前从托盘退出同数据目录的旧实例。

需要隔离调试数据时：

```powershell
npm run dev -- --user-data-dir=D:/Temp/raven-development
```

首次进入桌面，在“设置 → 模型设置”填写服务地址和密钥、测试并保存连接，然后选择模型。人格、联网搜索和知识库分别在对应设置中管理。

只打开已构建的前端页面时：

```powershell
npm run build:frontend
npm start
```

`npm start`不启用Vite热更新。`npm run dev:frontend`只运行前端开发服务器，不能代替完整桌面应用。

### 常用命令

| 命令 | 用途 |
| --- | --- |
| `npm run dev` | Vite热更新＋Electron＋Python后端联动开发 |
| `npm run typecheck` | Vue/TypeScript类型检查 |
| `npm run build:frontend` | 类型检查及前端生产构建 |
| `npm run build:backend` | 冻结独立Python后端及相关运行资源 |
| `npm run pack` | 生成Windows x64目录版，日常按需交付 |
| `npm run dist` | 生成主程序 Windows 安装包 |
| `npm run dev:remote-desktop` | 启动远程桌面客户端 |
| `npm run pack:remote-desktop` | 生成远程桌面 Windows x64 目录版 |
| `npm run dist:remote-desktop` | 生成远程桌面 Windows x64 安装包 |
| `npm run android:check` | 检查Android构建环境 |
| `npm run android:licenses` | 审阅/确认Android SDK许可 |
| `npm run android:sdk` | 安装指定Android SDK组件 |
| `npm run android:build` | 构建含原生聊天和网页兼容模式的 Android APK，并执行 Lint |
| `npm run tunnel:quick` | 无域名时临时开放浏览器访问入口 |

Windows目录版输出到 `release/<版本>/win-unpacked/`，使用时保留完整目录；APK输出到 `release/android/Raven-Watcher-<版本>-native-debug.apk`。Android额外需要JDK 17、Android SDK 35、Build Tools 35.0.0；初次构建生成本地调试签名，后续覆盖安装需保留同一签名文件。

迁移数据时，在桌面「设置 → 通用设置 → 数据备份」全量导出加密 `.raven` 文件。Electron 与 Go 可互相导入，支持整站或按模块恢复。 [迁移流程](packaging/BUILD.md#管理员整站备份与迁移)

个人带数据包包含数据库、业务文件和可解密的模型密钥，使用迁移密码加密；导入前可选择保留或覆盖已有数据。完整操作及构建条件见 [构建与交付](packaging/BUILD.md)，APK见 [Android安装端](mdSpace/mobile-android.md)。

### 远程桌面构建与连接

在仓库根目录完成首次准备后运行：

```powershell
npm run pack:remote-desktop  # 目录版
npm run dist:remote-desktop  # 安装包
```

目录版位于 `release/remote/<版本>/win-unpacked/`。安装包位于 `release/remote/<版本>/Raven-Watcher-Remote-<版本>-x64-Setup.exe`。安装版可运行安装目录中的 `Uninstall.exe` 卸载。

在主机开启「浏览器与手机访问」并保持主程序和隧道运行。远程桌面首次打开时填写主机的 HTTPS 服务地址，再用渡鸦账号登录。同一个安装包可在「服务地址」选择界面模式：默认「本地界面」使用随包 Vue 前端，断线后可在原窗口重连。「网页兼容模式」直接加载主机网页，可用于连接旧主机。两种模式共享登录会话及主机上的聊天和账号数据。构建命令会先编译前端。桌宠依赖的在线及离线打包方法见 [远程桌面构建说明](packaging/BUILD.md#渡鸦远程桌面)。

### 手机与固定域名访问

1. 在主机的「设置 → 通用 → 浏览器与手机访问」开启远程入口。
2. 完成Cloudflare域名接入、账户证书、隧道凭据、YAML、DNS绑定和Tunnel启动。
3. 手机浏览器或 APK 填写固定域名，使用渡鸦账号和密码登录。

完整流程统一维护在 [固定域名配置与排查](packaging/BUILD.md#固定域名访问)。修改本地hostname后还需同步DNS；此地址是配置目标，公网可用性取决于实际DNS、Tunnel和本机服务状态。

手机设置仅提供通用、人格、模型和联网搜索，其余管理模块在桌面使用。手机聊天顶部提供抽屉和聊天刷新，设置从抽屉进入；返回前台不自动刷新历史，切换聊天自动读取最新消息。APK更多菜单提供修改地址、重新加载和退出登录。修改手机网页后需重新执行 `npm run build:frontend`；网页更新通常无需重装APK，修改原生外壳后需重新构建安装。

## 状态/异常

### 数据位置

Electron 开发版和安装版共用 `%APPDATA%/Raven-Watcher/Raven-Watcher-electron/`。账号、SQLite、模型密钥、浏览器缓存和日志保存在此目录。旧根目录的数据可通过在旧版导出整站备份，再由新版管理员导入。关闭窗口默认隐藏到托盘，可从托盘退出。

模型密钥经 Electron 安全存储加密，渡鸦账号密码仅保存散列。单独复制数据库不等于迁移全部附件、知识文件或密钥上下文；换设备时使用[管理员整站备份与迁移](packaging/BUILD.md#管理员整站备份与迁移)，记忆另支持ZIP导出恢复。

项目 `knowledge/` 是预置/开发资料源，运行时系统库、用户库的实际地址以设置页面显示为准。安装资源包含builtin；开发时user源同步、内容覆盖保护和索引更新规则见 [知识库说明](mdSpace/knowledge.md)。

### 使用边界

- 模型调用依赖所配置服务的实际协议和能力；图像理解需视觉模型。音频输入/输出目前未接入。
- 文档向量检索需要可用Embedding模型；未配置时跳过相应检索。长期记忆和图谱可使用独立的关键词/结构检索，记忆可选向量召回。
- 文档以可解析文本为主，扫描PDF OCR尚未实现。知识库和记忆的向量索引更换模型后分别手动重建，原文与记忆文件保留。
- 手机、APK仍依赖已配置的主机服务和隧道；电脑休眠、退出程序或Tunnel停止后无法访问。APK 在原生 UI 和网页兼容模式之间切换，模型与 Python 服务始终运行在主机。
- Python自定义工具按受信脚本执行，不提供任意代码的安全沙箱。证书、隧道JSON、token、签名私钥和用户数据不写入文档或普通源码提交。
- Android工程已完成构建和签名检查；原生键盘、返回键等仍需结合实际手机验收，详细已验证范围见验证记录。

## 验收标准

按修改范围运行相应检查，完整命令以package.json为准：

```powershell
npm run typecheck
npm run test:backend
npm run test:desktop
npm run test:mobile
npm run test:android
```

常用专项还包括 `test:personas`、`test:cognition`、`test:cognition-pagination`、`test:knowledge-folders`、`test:remote`、`test:chat-attachments` 等。测试采用隔离数据和合成模型时，不代表真实供应商、公网DNS或Android真机已验证。逐次结果见 [验证与交付状态](mdSpace/verification.md)。

## 其他

### 文档索引

| 文档 | 内容 |
| --- | --- |
| [需求基线](mdSpace/requirements.md) | 已确认范围和迭代约束 |
| [整体架构](mdSpace/architecture.md) | 端职责、Agent执行与模块边界 |
| [桌面与访问网关](mdSpace/desktop.md) | Electron、密钥、数据与手机访问 |
| [对话模块](mdSpace/frontend/chat.md) | 消息、草稿、模型/人格、移动交互 |
| [设置模块](mdSpace/frontend/settings.md) | 设置布局、模型、人格与主题 |
| [知识库](mdSpace/knowledge.md) | 文件扫描、Embedding、索引与引用 |
| [长期记忆与图谱](mdSpace/cognition.md) | 提取、维护、分页、图谱与备份 |
| [工具系统](mdSpace/tools/tool-system.md) | Python工具与执行约束 |
| [技能系统](mdSpace/skills/skill-system.md) | 技能组织与接入 |
| [Agent运行时](mdSpace/backend/agent-runtime.md) | LangChain/LangGraph任务执行 |
| [Android安装端](mdSpace/mobile-android.md) | 原生聊天、网页兼容与构建说明 |
| [构建与远程访问](packaging/BUILD.md) | 桌面/APK/带数据包及完整固定域名配置 |
| [开发约定](mdSpace/development-conventions.md) | 模块、类型、注释与开发规范 |
| [验证记录](mdSpace/verification.md) | 已完成检查及未验证边界 |

本README提供项目入口，具体规则由对应模块文档维护。项目面向个人使用。

## 待确认项

后续增强与原生移动端重构按 [待开发记录](mdSpace/backlog.md) 及后续确认推进，不视为已实现功能。
