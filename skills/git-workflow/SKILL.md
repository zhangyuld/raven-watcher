---
name: git-workflow
triggers: ["检查仓库有没有未提交的改动", "检查未提交的改动", "提交当前改动", "推送当前分支", "同步远程分支", "git status", "git commit", "git push"]
description: 按用户的 Git 开发习惯提交、同步 origin/upstream、soft 撤销未发布提交，以及将已提交的来源分支依次合并并推送到多个目标分支。跨项目持久化提交排除数组，提交和推送前强制同步门禁（先 fetch，确认本地已包含远程更新）及 message 校验，冲突时暂停并核验后继续。用于实际 Git 操作请求，不用于普通代码开发或单纯讲解 Git。
---

# Git 开发工作流

在用户授权的仓库与分支范围内执行操作。每次输出结果；异常要说明失败步骤、当前现场、已完成部分及恢复建议。先方案后改代码的项目规则仍生效；用户明确要求提交、合并或回撤时，执行对应已授权操作，不额外重复确认同一操作。

在渡鸦中使用 `run_python` 时，将示例中的 `<当前skill目录>/scripts/文件名.py` 写为 `path: skill://git-workflow/scripts/文件名.py`。将子命令、`--repo` 和仓库绝对路径分别放入 `args`，由渡鸦查找本轮已加载技能的脚本。

## 普通提交快速路径

用户已给出或确认合法 message，且仓库路径明确时，直接调用当前安装 skill 的预置脚本一次：

```powershell
python '<当前skill目录>/scripts/git_workflow.py' commit --repo '<仓库绝对路径>' --message 'fix: 修复问题' --all
```

- commit 内部已经检查状态、fetch、过滤暂存和冲突，不再串行运行 status → preflight → commit。status 只用于用户查看状态；preflight 只用于用户明确要求先检查且暂不提交。
- 直接使用预置文件，不生成临时 Python/PowerShell/包装脚本，不复制或重写 Git 检查逻辑。只有用户要求开发或修复 skill 时才修改脚本。
- 普通提交会检测根目录 package.json 的 scripts.commit 与本机 pnpm，存在可用项目入口时优先 pnpm；交互脚本需明确 --interactive 和交互终端，不能猜测输入或失败后静默改用 Git。普通提交按本节即可执行，不读取整份脚本、合并/回撤参考或全部历史记录，不运行技能测试、安装依赖、重复探测已经可用的运行时。
- 只提交已暂存内容时不加 --all；缺少合法 message 或仓库范围不明时先询问必要信息，不能猜测提交范围。
- 脚本返回 needs_user 时才读取对应异常参考并继续，必要确认仍然每次询问。
- 结果含 timings：各阶段、各远程 fetch、Git 命令数量与耗时。它测量脚本执行，不包含模型思考、工具启动与审批等待；不能把它当作整轮耗时。

## 路由与执行方式

仓库范围明确后，由预置命令内部确认实际 worktree、当前分支、工作区/暂存区、未完成操作及远程，无需在外部重复整套检查。默认 origin；有已配置且属于主仓库的 upstream 时检查主仓库更新，不猜测或擅自添加地址。

本地 Git 操作优先用 [scripts/git_workflow.py](scripts/git_workflow.py)，Python 3.10+ 标准库及 Git CLI。只有复杂操作、参数不清楚或异常处理时，按需读取对应参考；普通提交使用上面的快速路径：

- 提交、排除规则、fetch、stash 后同步和主仓库更新：[提交与同步](references/commit-and-sync.md)。
- A 合并到 B/C、push、冲突暂停与继续：[合并与恢复](references/merge-and-resume.md)。
- soft 回撤、其他常见场景及脚本不可用时降级：[恢复与其他操作](references/recovery.md)。

脚本命令必须传入仓库绝对路径，不依赖终端当前位置。通过参数数组执行 Git，文件名用 NUL 列表及 literal pathspec 处理，不把用户描述拼成 shell 命令。脚本返回非零或 needs_user 时停止相应流程，并阅读嵌套 cause；不自动重试网络操作或跳过检查。

## 跨项目排除数组

用户说“以后提交排除这些文件”时，立即将明确的路径保存到**当前已安装 skill 的 `data/exclusions.json`**。默认 global，跨项目、跨对话保留；路径相对于仓库根目录。默认 category 为 untracked；components.d.ts、auto-imports.d.ts 的根目录精确路径预置为 tracked-local，有不同目录时按用户提供路径补充。支持精确文件、目录及用户明确提供的 glob；不将一个文件名擅自扩大为所有同名文件。

提交当前变更时先过滤，随后仅暂存允许的明确路径，禁止先 git add . 再排除。分类 untracked 排除尚未跟踪/尚未首次提交的新增文件；tracked-local 排除已跟踪文件的本地变更。过滤发生在 git add 前，禁止通过暂存后恢复来处理。排除文件已暂存时停止提交并列出文件，保留 index 和工作区，不自动 restore、reset 或 rm --cached。rename 任一端命中排除时整组排除，避免只提交删除或新增的一半。全部变化被排除时报告无可提交内容。

不修改项目 .gitignore，不安装 hook；规则只约束通过本 skill 进行的操作。排除不能删除已存在的历史，也不能从 A 的完整提交中悄悄剔除文件后再称作正常 merge。替换安装包时保留现有 data；未安装时使用本地开发副本的 data，安装时迁移已有偏好。

## 提交与远程更新

普通 commit 必须使用用户提供或明确确认的 message：`type(scope): 描述`，scope 可选，支持 !。类型允许 feat、fix、docs、style、refactor、perf、test、build、ci、chore、revert。缺少 message、非法类型或空描述则拒绝；可建议候选，不能替用户默选。

提交和推送前必须 fetch origin/明确目标远程及已配置的 upstream，再比较对应分支的更新。fetch 不更新本地分支；behind 必须为 0，确认远程已有提交全部包含在本地后才能继续。网络/权限失败则停止，不能基于旧引用提交。当前已领先并不等于没有落后，必须分别检查 ahead/behind。新分支或追踪映射不同先确认，不擅自改 tracking。

存在遗漏更新时**每次重新询问**：本次 stash 后 pull 并恢复，还是自行处理或取消。不保存为未来默认；检查点仅记录本次执行状态，不复用确认。仅落后且可快进时执行 pull --ff-only；分叉时用户另选 soft 回撤、rebase 或其他方式，不能自动 merge 后 push。

stash 使用具体对象编号，包含需要保存的未跟踪文件、不自动包含被 Git 忽略的文件。恢复采用 apply --index，核对后再删除该具体条目；恢复冲突时保留 stash，暂停并给出建议。

主仓库同步前核对本地、origin 与 upstream 的分支映射和历史。名称不同、分支缺失或双边独立提交时进行二次确认；同名且 upstream 单纯领先是正常更新。默认只允许 merge --ff-only 快进到 upstream 的明确分支，不创建合并提交；分叉就停止。只有用户本次明确要求产生合并提交时，才执行 upstream-sync --allow-merge --confirmed，并按需要二次确认映射。只要求本地同步时不自动 push。

## 跨分支合并与冲突

“将 A 合并到 B、C 并 push”授权对应目标推送；只说合并则不附带推送。明确仅几个提交时采用 cherry-pick，而不是整分支 merge。

未提交修改要先提交或明确 stash；仅暂存 index 不能作为可切分支的安全保存。stash 内容不参与 merge；如果要包含这些修改，先提交。来源固定到已确认的提交 SHA，所有目标使用同一来源。

仅在用户明确要求业务分支合并时，逐目标执行检查、fetch、同步门禁、业务 merge、核验、push。远程同步不能借此变成自动业务 merge。合并产生提交时也优先检测项目 pnpm 入口，交互暂停后可用 resume --interactive 继续；自动 message 使用 `chore(merge): merge A into B`；快进遵循项目策略，不强行生成提交。B 成功后 C 失败，保留 B 的成果，暂停 C，不自动回撤 B。

发生冲突交给用户在 Git 面板处理。用户要求继续时重新检查仓库、目标分支、来源、index 冲突、可疑新增标记、未完成操作、提交关系及远程更新。不能只凭“处理完了”继续；面板已完成提交时核验后直接续推，不重复 commit。未解决的冲突绝不提交或 push。Git 状态检查不能替代对业务语义的人工判断。

## 回撤与边界

用户明确要求撤销忘记同步造成的错误提交时，默认 soft：保留 index 和工作区，先回撤，再由用户选择同步方式，解决后重新提交。不要用“先保留错误 commit 再 merge push”替代。

先检查当前 SHA、回撤范围和远程发布状态。脚本支持一个已确认且未发布的普通 HEAD 提交；多次提交、初始提交、merge 提交或已发布历史需专门分析与确认，不套用 HEAD~1。记录回撤前后 SHA，不自动 hard reset、force push、clean 或丢弃用户修改。

## 每次输出

- 成功：实际分支、提交 SHA、message、文件数量/清单、排除项；合并/push 分目标列结果，说明当前停留分支。
- 无变化：说明已包含来源、远程无需更新或过滤后无可提交内容，不伪称新增 commit。
- 异常/人工操作：具体失败步骤、原因、当前分支与未完成操作、冲突文件、已完成与未执行部分、stash/checkpoint 位置、建议命令及继续条件。Git 报错只是诊断信息，不能作为唯一解释。
- 只输出与本次相关的日志和 diff，远程地址中的凭据须隐藏。普通 commit 不意味着 push 已成功。

所有 runtime data 保存在当前 skill 的 data 中；v1 排除配置迁移为 v2 时原规则归入 untracked，保留原路径、match 和 scope。tracked-local 不会清除远程已有文件，也不能阻止历史提交的 push。每个 worktree 使用独立检查点，不能把 A 项目或其他 worktree 的流程带到当前仓库。确认标志不持久化为偏好；恢复本次明确授权的任务仍须核验实际现场。

## 查询与单独推送

查询用 [scripts/git_inspect.py](scripts/git_inspect.py)，只读：不 fetch、不写 index、不动引用，可在提交或推送前反复调用。

```powershell
python '<当前skill目录>/scripts/git_inspect.py' status    --repo '<仓库绝对路径>'
python '<当前skill目录>/scripts/git_inspect.py' rev-parse --repo '<仓库绝对路径>'
python '<当前skill目录>/scripts/git_inspect.py' log       --repo '<仓库绝对路径>' --limit 20 [--ref origin/master] [--files]
python '<当前skill目录>/scripts/git_inspect.py' reflog    --repo '<仓库绝对路径>' --limit 20
python '<当前skill目录>/scripts/git_inspect.py' branches  --repo '<仓库绝对路径>'
python '<当前skill目录>/scripts/git_inspect.py' remote    --repo '<仓库绝对路径>' [--remote origin]
```

- status 给出分支、HEAD、未完成操作、冲突、暂存、已跟踪修改和未跟踪文件；判断“文件还在变更中”先看这里，未跟踪文件不等于提交遗漏。
- log 用 --limit 控制条数，--ref 可指定分支或提交，--files 附带每个提交的文件清单；total_commits 是可达提交总数。
- reflog 用于核实是否真的发生过 commit/reset/回撤；为空说明记录已被清理，不能据此推断历史。
- remote 只做 ls-remote 读取，不 fetch；ahead/behind 基于本地远程跟踪引用，tracking_is_fresh 为 false 说明远程已变化，推送前需刷新。
- 查询结果不能替代 commit 内部的 fetch 与冲突门禁。

单独推送用 [scripts/git_push.py](scripts/git_push.py)，固定顺序：核现场并固定分支/SHA → fetch 目标远程及 upstream → 确认 behind=0 → 复核分支/SHA → 推送固定 SHA → ls-remote 回验。

```powershell
python '<当前skill目录>/scripts/git_push.py' push --repo '<仓库绝对路径>' [--remote origin] [--branch master] [--dry-run]
```

- 通过 git_workflow.py 的共用 publish/fresh_gate 检查目标远程和 upstream；落后或分叉均停止。给出本次处理选项，不自动 pull、merge、rebase 或新建提交。
- 存在未完成操作或未解决冲突时停止；工作区未提交改动只作提示，不随推送。
- 本地不领先时不产生空推送；推送后远程 SHA 与本地 HEAD 不一致按失败处理，不声称成功。
- 默认禁用强推；仅 --force-with-lease 加 --confirmed 才允许，绝不使用无保护的 force。
- 试跑用 --dry-run：仍会 fetch 并检查，只执行 push --dry-run。
- push 只发布已提交内容；提交仍走上面的 commit 快速路径。提交后发现远程又有更新只停止推送，不自动 merge 补救。显式目标分支不同于本地分支时，需本次 --confirmed 确认映射。

## 固定命令顺序与预置脚本

日常提交：本地现场及 message 检查 → fetch → 确认本地已包含 origin/upstream 更新 → 过滤排除文件 → add → 核验冲突和分支/HEAD → git commit 或 pnpm commit。若当前落后或分叉，停在 add/commit 之前，等待用户本次同步决定；同步结束再重新检查后提交。

提交后推送：使用预置 git_push.py，其调用共用 publish。fetch 后再次检查双方历史，只允许发布固定且已确认的 SHA；远程中途更新导致非快进拒绝时保留本地提交，等待用户决定，不自动生成 Merge branch 等整合提交。显式 lease 参数也不能绕过 behind 门禁。

共享逻辑固化在 scripts/git_workflow.py（fresh_gate/assert_identity/publish），独立推送通过 scripts/git_push.py 直接调用。不得每次生成 Python/PowerShell 包装脚本或在聊天中重写检查逻辑。只读 inspect 不能替代提交/推送门禁。

交互提交器无法原子锁住远程历史：执行前检查并固定本地身份，返回后再检查远程；若远程已经更新，报告实际已创建的本地 SHA 并停止，不自动 merge、重提或 push。后续推送仍须经过新的实时检查。
