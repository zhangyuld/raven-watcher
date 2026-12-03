# 渡鸦 Raven-Watcher

渡鸦是面向个人使用的本地 Agent 应用。Windows 主机托管 Vue 界面、Python 后端和本地数据，通过 OpenAI 兼容协议连接在线模型，并结合工具、技能、知识库、长期记忆和认知图谱完成对话与任务。Android、手机浏览器和 Windows Remote 客户端可以连接同一台主机。

`master` 是仓库入口，保留项目说明和可单独查看的技能、工具及知识资料。应用源码、构建命令、安装说明和功能细节见各分支的 README。

## 选择分支

| 分支 | 适合的场景 | 桌面主机和远程客户端 |
| --- | --- | --- |
| [`deploy-go`](https://gitee.com/zhangyuld/raven-watcher/tree/deploy-go) | 新使用者和后续开发。后续主要维护此分支。 | Go + Wails 使用系统 WebView2，主机通过 Windows DPAPI 加密模型密钥。主机和 Remote 提供 Windows x64 便携包。Remote 支持内嵌界面和断线重连，遇到旧主机协议时可用系统浏览器打开。 |
| [`deploy-electron`](https://gitee.com/zhangyuld/raven-watcher/tree/deploy-electron) | 已有 Electron 部署，或需要 Windows 安装包和 Electron 桌面功能的用户。 | Electron 主机与 Remote 提供目录版和 Windows x64 NSIS 安装包。主机和 Remote 支持托盘操作，Remote 提供本地界面与网页兼容模式，并可使用桌宠接收任务完成通知。 |

- [Go/Wails 版 README](https://gitee.com/zhangyuld/raven-watcher/blob/deploy-go/README.md) · [Go 构建与交付说明](https://gitee.com/zhangyuld/raven-watcher/blob/deploy-go/packaging/BUILD.md)
- [Electron 版 README](https://gitee.com/zhangyuld/raven-watcher/blob/deploy-electron/README.md) · [Electron 构建与交付说明](https://gitee.com/zhangyuld/raven-watcher/blob/deploy-electron/packaging/BUILD.md)

已克隆仓库时，更新远端分支列表后任选一条 `git switch` 命令。两个分支都可以构建 Android 客户端，环境和版本以各自的 README 为准。

```sh
git fetch origin
git switch deploy-go
# 或切换到 Electron 稳定版
git switch deploy-electron
```

## 两个分支共有的功能

- **聊天与任务**支持流式正文、折叠思考与执行记录、Markdown、停止、重试、编辑重发、置顶、历史分页和独立草稿。
- **模型与人格**支持多组 OpenAI 兼容连接、连接测试、模型切换，并可分别为人格、讨论调度和 Embedding 配置模型。同一对话可由最多三个人格参与讨论。
- **工具、技能与联网检索**支持内置 Python 工具、可复用任务流程、技能选择、搜索和网页读取。回答可展示参考来源。
- **知识库 RAG**支持系统内置和用户自定义知识库，提供文件导入、目录扫描、关键词与向量混合检索、原文引用和索引维护。
- **长期记忆与认知图谱**支持跨会话记忆、后台提取、候选审核、来源追溯、实体与关系维护及交互式图谱。
- **附件和多端界面**支持文档和图片附件、预览、下载、浅色和深色主题。Android 提供原生聊天和网页兼容模式，手机浏览器与 Windows Remote 通过渡鸦账号连接主机，可使用 Cloudflare Tunnel 固定域名或临时地址。
- **账户和数据备份**支持本地账户隔离。管理员可在「设置 → 通用设置 → 数据备份」全量导出加密 `.raven` 文件，在 Electron 和 Go/Wails 之间双向导入，并选择整站恢复或按模块恢复。

## 本分支保留的资源

| 目录 | 内容 |
| --- | --- |
| [`skills/`](skills/) | 可复用技能说明、参考资料和配套脚本 |
| [`tools/`](tools/) | Python 工具、工具目录和运行器，使用方式见 [工具说明](tools/README.md) |
| [`knowledge/`](knowledge/) | 内置知识文档、知识资料及其说明，内置资料见 [使用说明](knowledge/builtin/使用说明.md) |
