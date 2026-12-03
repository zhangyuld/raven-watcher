# 提交、排除与同步

## 参数约定

以当前技能脚本绝对路径代替 `<skill>/scripts/git_workflow.py`，所有仓库路径为绝对路径。命令以下用 PowerShell 示意；执行工具应传入参数数组，不直接插入用户文本。

```powershell
python '<skill>/scripts/git_workflow.py' commit --repo 'D:/Projects/example' --message 'feat(user): 新增筛选' --all
```

上述为普通提交唯一入口，不在前面再运行 status/preflight。用户单独要求查看状态时运行 status；明确只检查不提交时运行 preflight，二者不是提交的前置步骤。直接调用已安装脚本，不每轮生成包装脚本。

`--all` 表示用户要求提交当前全部变更，经排除后才暂存。用户只要求提交已暂存内容时不传 --all，避免把未暂存修改或部分暂存文件的剩余内容加入。首次提交/远程新分支需明确同意后传 `--allow-new-branch`；普通提交不自动 push。

返回 `committed` 时显示 branch/sha/message/file_count/included/excluded/excluded_by_category/commit_entry。`unchanged` 表示未创建新提交。失败时展示 problem/advice/details，若发生 commit hook 失败，暂存内容仍保留；修复 hook 问题后重新检查并提交，不能自动跳过 hook。

## 排除数组

```powershell
python '<skill>/scripts/git_workflow.py' exclude add --pattern 'generated.md' --category untracked
python '<skill>/scripts/git_workflow.py' exclude add --pattern 'build' --match directory
python '<skill>/scripts/git_workflow.py' exclude add --pattern '**/*.generated.md' --match glob
python '<skill>/scripts/git_workflow.py' exclude add --pattern 'components.d.ts' --category tracked-local
python '<skill>/scripts/git_workflow.py' exclude add --pattern 'auto-imports.d.ts' --category tracked-local
python '<skill>/scripts/git_workflow.py' exclude list
python '<skill>/scripts/git_workflow.py' exclude remove --pattern 'generated.md'
# 用户明确要求清空才执行
python '<skill>/scripts/git_workflow.py' exclude clear --confirmed
```

默认 category=untracked、精确路径和 global 范围，不把 `generated.md` 自动扩为所有子目录。目录匹配包含目录本身和子路径。glob 使用大小写敏感的 fnmatch，* 可以跨路径分隔符，**/ 前缀也覆盖仓库根文件；不要把它说成 .gitignore 的完整语法。Windows 文件名大小写存在歧义时按 git status 返回的路径核对。仅某个项目生效时使用 `--scope 'D:/Projects/example'`，移除时使用原 scope/match/category。

v2 的每项新增 category：untracked、tracked-local。前者只匹配未跟踪与尚未首次提交的新增文件（含误暂存的新文件），后者只匹配既有跟踪文件的修改、删除和已识别的重命名。新文件若仅配置 tracked-local，不会自动被该类规则排除；同名路径可分别配置两类。

只把过滤后的明确文件交给 git add；已暂存排除项返回 excluded_staged 并停止，不更改任何暂存内容。用户在 Git 面板取消相关暂存后再继续。rename 任一端在其跟踪分类下命中时按整组处理。

v1 原规则默认迁移为 untracked，不自动猜测为 tracked-local；迁移命令为 exclude migrate，读取旧配置不会每轮写盘。迁移与升级保留原 scope/match/path，并补充两个已确认的根目录声明文件 tracked-local 规则。文件若在 src 等子目录，必须按实际路径补充，不擅自扩大范围。

数组原子保存并去重，损坏时停止，不恢复为空数组。权限不足不能声称记住了配置。安装或更新 skill 时保留已使用的 exclusions.json 和 workflows，不覆盖用户偏好。

## fetch 与用户选择

preflight/commit 内部实时 fetch origin，并 fetch 存在的 upstream。只做 status 不访问远程。远程落后或分叉返回 needs_user，普通提交还没有暂存文件。

提示例：

> 当前 main 比 origin/main 落后 2 次提交，本轮未执行 commit，工作区内容仍保留。请选择本次 stash 后同步并恢复，或自行处理。分支有独立本地提交时需要另选回撤/rebase 策略。

只有用户本次选择后执行：

```powershell
python '<skill>/scripts/git_workflow.py' sync-origin --repo 'D:/Projects/example' --stash --confirmed
```

只有干净工作区时可不加 --stash。使用 pull --ff-only，分叉时在创建 stash 前停止。stash 保存 staged/unstaged 和 untracked，忽略文件不默认包括；子模块或嵌套仓库可能导致未完整清空，必须停止并核实。

stash SHA 和本轮状态记录在 data/workflows/<worktree哈希>-sync.json。恢复冲突时保留原 stash，说明冲突文件和 SHA；不要循环调用 sync-origin 或重复 apply 已部分恢复的 stash。按 recovery.md 完成人工恢复并执行 sync-finish 后，再运行提交检查。记录的本轮 stash 不等于记住了下次用户选择。

新远程提交可能在 fetch 后发生；push 被拒绝时再 fetch 并重新询问，不 force push，也不能承诺 fetch 之后远程不会变化。

## upstream 同步

先读取 status 和 remote 分支，展示本地/origin/upstream 名称、缺失情况及独立提交。

```powershell
python '<skill>/scripts/git_workflow.py' upstream-sync --repo 'D:/Projects/example' --upstream-branch main --confirmed
# 名称不同、缺失或历史双边独立时，用户二次确认后才加
python '<skill>/scripts/git_workflow.py' upstream-sync --repo 'D:/Projects/example' --upstream-branch master --confirmed --mapping-confirmed
```

它默认仅快进到指定 upstream 分支，不创建提交；分叉时停止。用户本次明确要求业务合并后，才加 --allow-merge --confirmed，必要时还需 --mapping-confirmed；不自动 push。工作区必须干净，origin 更新须先处理。冲突中断后用 resume 核验并继续，不再次启动 merge；来源 SHA 固定，若 upstream 中途又更新会停止并要求重新确认。主仓库分支映射不同的普通提交，脚本会保守停止；由模型按已确认映射执行等价 fetch/ancestry 检查和提交，不能跳过主仓库更新检查。

## 阶段耗时

成功、无变化和常规 needs_user 错误的 CLI 输出包含 timings：

- total_ms：本次脚本执行耗时，不含模型思考和工具审批等待。
- git_commands / git_ms：本次 Git 子进程数量及累计时间。
- stages_ms：普通提交的 local_check、remote_check、filter_and_stage、conflict_check、commit_and_hooks、result。
- fetch_ms：各远程 fetch 耗时，是 remote_check 的子项，不重复相加。

普通提交每次仍实时 fetch 每个所需远程一次，不跨请求缓存。排除数组在本次过滤中只加载一次，下次操作重新加载；operation 检查使用 worktree git dir 直接读取标记文件，index/HEAD/冲突状态不跨修改复用。

若 remote_check 较慢，查看 fetch_ms 判断网络或远程问题；commit_and_hooks 较慢则检查项目 hook/签名；脚本耗时很短而整轮很长，检查重复工具调用、临时脚本生成、模型或审批等待。保留原 hook 和每次人工同步选择，不通过跳过检查来加速。

## 优先 pnpm commit

优先入口的条件是：仓库根目录 package.json 定义非空 scripts.commit，且 PATH 中能找到 pnpm。检查只读配置与查找可执行文件，不试运行提交、不调用 pnpm install/dlx 或探测版本下载工具。

- 直接脚本 `git commit`：执行 `pnpm run commit -F -`，通过标准输入传入已确认 message，不将用户 message 拼到 Windows .cmd 命令行中。pnpm 会将脚本名后的参数传给该脚本，见 [pnpm run 官方文档](https://pnpm.io/cli/run)。
- Commitizen/czg/自定义脚本：不能假设支持 -m/-F 或猜测问答。预置入口在暂存前返回 pnpm_interactive，通过交互终端运行原 commit 命令并加 --interactive；保留 --repo/--message/--all 等原参数。合并暂停时使用 resume --interactive。非 TTY 不会自动尝试交互。
- 项目未定义入口或 pnpm 不在 PATH：使用 Git 并在 commit_entry.reason 告知原因。若声明 pnpm 后实际依赖、hook 或执行失败，停止，不自动重试 Git，避免重复提交或绕过项目流程。
- commit/precommit/postcommit 中可见的 git add、commit --all、push/reset 等操作会阻止执行；模型还需按需核对脚本引用的工具，避免间接自行暂存或推送。交互也不能绕过排除规则。
- pnpm 返回后核对实际 HEAD、分支、父提交、合法且匹配的 message 和提交文件范围。异常可能已经创建提交；显示 SHA 和日志后停下，不自动 amend/reset/push。项目 formatter 可改选中文件内容，但不能悄悄扩大文件范围。

如果项目需要支持其他可明确验证的非交互参数合同，应先扩展预置适配并测试；不要每次现场生成临时包装脚本。交互输出在终端展示，JSON 总结显示提交结果。

## 提交与发布的硬性顺序

共用 fresh_gate 每次获取目标远程和 upstream 更新，并要求 behind=0；fetch 成功不代表本地已经同步。存在遗漏就停止，不执行 add/commit/push。用户每次选择 stash 后仅快进同步、soft 回撤后的重提或人工方案，不记住默认选择。

普通 commit 不调用 pull/merge。提交后远程又更新时 publish 只报告并停止；不能为了推送成功而自动制造合并提交。pnpm commit/precommit/postcommit 中可见的 git pull 也被阻止。

upstream-sync 默认仅快进；分叉后若用户明确要求一次业务合并，调用 upstream-sync --allow-merge --confirmed。旧的 upstream 合并检查点若没有显式合并授权，resume 需要重新确认并加 --allow-merge --confirmed。

门禁返回的 branch/head 为本次核验基线。暂存后和推送前重新检查，发现面板切分支或移动 HEAD 时停止，不把另一个提交作为本次结果。网络与远程可能在检查后继续变化；常规推送仍受 Git 非快进保护，绝不以自动整合或强推修复。
