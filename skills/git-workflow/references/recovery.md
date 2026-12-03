# 回撤、其他操作与降级

## 默认 soft 回撤

用户明确要求撤销忘记同步造成的提交时，fetch 后检查日志和发布状态，提供待撤销 SHA、message、回撤点，再按已确认范围执行：

```powershell
python '<skill>/scripts/git_workflow.py' soft-undo --repo 'D:/Projects/example' --expected-head '<完整HEAD SHA>' --confirmed
```

只处理一个尚未发布的普通 HEAD；保留 index/worktree 内容，并记录回撤前后 SHA。已发布、初始/merge 提交、多个提交需要额外确认范围，不自动改成 hard。分支历史不能仅由 HEAD~1 推断为用户目标。

发布检测依赖已 fetch 的已知远程引用。受限 refspec、远程历史被改写或其他未配置仓库无法完全证明提交未发布；存在相关迹象时先询问，不宣称绝对未发布。已发布提交通常讨论 revert，得到明确指令后再执行；不自动 force push。

soft 之后不是自动结束：本次选择 stash/sync 或人工处理 origin，恢复并解决冲突，再使用合法 message 重新提交。不要默认保留原错误提交并 merge 后 push。

如需恢复误 soft 的提交，先核对记录 before/after SHA、当前 HEAD 及 index/worktree；恢复引用可能影响当前暂存差异，先说明具体效果。不得默认用 reset --hard 恢复。

## 常见请求预设

| 请求/情况 | 方法与边界 |
| --- | --- |
| 查看当前情况 | status、分支、diff、日志；说明 staged/unstaged/untracked 区别 |
| 取消文件暂存 | restore --staged -- 明确路径，保留工作区；unborn 分支用 rm --cached，不删除文件 |
| 只提交已暂存内容 | 不加 commit --all；保留部分暂存，不扩大提交范围 |
| 改最后一次 message | 用户明确授权且核实发布状态后 amend；不以 amend 绕过 fetch/message 检查 |
| 已发布提交撤销 | 明确授权后 revert，冲突暂停；不默认重写远程历史 |
| 分叉/忘记同步 | 本次让用户选 soft、rebase 或人工方式；不保存选择为默认 |
| 无 tracking/远程分支 | 确认首次推送和目标，再明确设置 upstream；不猜测远程 |
| detached HEAD | 先确认保留提交和目标分支，不自动丢弃 detached 提交 |
| 目标被 worktree 占用 | 用对应 worktree 或让用户处理；不强制抢占分支 |
| 子模块/嵌套仓库 | 分别检查，顶层 stash 不等于子仓库已保存 |
| hook/签名失败 | 展开原因并保留 staging，不自动 --no-verify 或关闭签名 |
| push 被拒绝 | 明确认证、权限、保护规则或非快进原因；重新 fetch，禁止静默强推 |
| merge/rebase/cherry-pick 中断 | 用户确认继续或中止；先检查相应 HEAD、index 与标记 |
| 清理/丢弃文件 | 先提供具体范围与预览，仅用户明确要求才执行；不作为常规回退 |

每种操作都输出实际结果；“用户自行处理”时给出针对当前状态的建议，不只列通用 Git 命令。

## stash/sync 的人工恢复

sync 检查点记录仓库、原分支、pull 阶段和具体 stash SHA。恢复失败时不删除 stash，不自动重试 apply。先看 git status 和 stash show，确认是否已经部分恢复。

- pull 失败、stash 尚未 apply：确认分支与记录匹配，处理远程更新后对记录中的 SHA 恢复。
- apply 已产生冲突：在面板解决并暂存，核对已恢复全部修改；只删除记录中的具体 stash 条目，不能假定 stash@{0}。
- 面板已经恢复或删除 stash：核实内容与恢复范围，不重复 apply/drop。
- 人工恢复结束并确认原 stash 内容完整后，执行以下命令；它检查原仓库/分支、冲突和远程更新，只删除匹配的原 stash 并标记 done，随后重新运行 preflight/commit。

```powershell
python '<skill>/scripts/git_workflow.py' sync-finish --repo 'D:/Projects/example' --confirmed --restored
```

upstream 同步的 merge 冲突复用 resume：确认来源引用及记录 SHA，解决后 fetch 并确认没有新远程变更，再用 typed message 完成。不能重新执行 upstream-sync 发起另一次 merge，也不能绕过 origin 更新检查。

## 脚本不可用时

Python/Git 不可用、data 目录不可写或脚本无法启动时报告具体问题。可使用可用的 Git CLI/连接器按同等检查执行，仍须持久化排除数组、过滤后暂存、fetch、冲突检查和 message 校验；无法满足时停在预览/建议，不直接提交。

读取已有配置失败不能改用空排除数组。记录失败不能声称用户偏好已记住；检查点失败不能盲目切下一个目标。需要平台权限时走正式流程，不反复向用户询问已经明确授权的操作。

操作成功但输出/状态保存失败时，以仓库实际 SHA、远程 SHA 和 Git 操作状态为准；核实后更新检查点，不能仅因工具报错再执行一次 commit/push。锁只协调本脚本，外部 Git 面板仍可能改变仓库；每个阶段都需要复核。

当前自动提交排除逻辑不会调用取消暂存；只有用户明确提出“取消指定文件暂存”时，才使用本表中的 restore --staged 等手工操作方法。pnpm 执行失败后先核实 HEAD 是否已变化，再按明确授权的 soft 回撤流程处理，不能盲目再次 commit。
