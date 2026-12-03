# 合并与恢复

## 创建流程

先确认来源已提交或明确保存。index 暂存不等于安全保存：git switch 可能把修改带到目标，也可能拒绝切换。需要包含来源修改时先执行规范的提交；只合并既有历史时，可经用户明确选择运行 stash push --include-untracked，记录具体 SHA，之后再启动流程。不自动清理 ignored 文件或子模块。

```powershell
python '<skill>/scripts/git_workflow.py' merge --repo 'D:/Projects/example' --source A --targets B C --push
python '<skill>/scripts/git_workflow.py' resume --repo 'D:/Projects/example'
```

只有用户要求推送 B/C 才加 --push。本地不存在但 origin 存在的目标可创建明确的 tracking 分支；双方都没有则停止。原分支和固定来源 SHA 会写入 data/workflows/<worktree哈希>-merge.json；当前版本完成后停留最后目标分支，输出当前分支，不擅自恢复来源 stash 到目标分支。

来源未发布不等于未提交，可以合并固定的本地已提交 SHA。普通目标 ahead 会被输出，应检查是否包含用户不希望推送的旧提交；请求范围不明确时先询问。目标 behind 或分叉时暂停，用户本次选择同步方案，不复用上一目标/上一任务选择。

按目标串行检查、fetch、merge --no-commit、冲突/提交关系验证、必要时通过项目 pnpm 优先入口创建 chore(merge) 提交和 push。快进或来源已经包含不必创建提交；结果显示实际最新 message，不声称它是新建合并提交。

## 冲突后继续

异常报告必须展开 checkpoint 中 error/cause：

- 暂停分支、当前阶段和固定来源 SHA；
- B 等已完成分支及其 push 状态；
- C 等尚未执行分支；
- 冲突路径或网络/权限报错；
- 建议的下一步以及何时能说“继续”。

发生合并冲突时保留现场，不自动选择 ours/theirs。用户在 Git 面板解决文件并暂存，再说“继续”，执行 resume：它检查 index 未解决项、新增标记、MERGE_HEAD 是否指向固定来源；仍未提交则 fetch 后创建规范 message。面板已经提交时检查完整变更中的冲突标记、合法 message 和双父合并关系；存在额外提交时要求重新确认范围，再进入 push，不重复 commit。

处理冲突建议示例：

> B 已合并并推送成功。当前停在 C，app.txt 存在合并冲突，C 尚未提交或推送。请在 Git 面板编辑为最终内容并暂存；可以仅暂存后让我继续，也可以使用合法 message 完成合并提交。不要重复运行 merge，随后说“继续”。

只将冲突文件 git add 并不能证明内容已解决，需要核对残留标记和业务含义。用户面板提交本身发生在脚本外，仍须在恢复流程中复核已提交的变化。

## 中断、拒绝与终止

- push 拒绝时停在 push 阶段，来源合并已完成；修复权限/网络后 resume，不重复 merge。
- origin 在中途新增提交时暂停，再让用户决定处理；不自动 force push 或产生额外 merge。
- 用户切分支、修改 HEAD、启动其他 Git 操作时停止，核实实际变化，不能把旧检查点当作新的授权。
- 用户明确中止当前 merge 时才执行 merge --abort；不会自动撤销此前 B 已推送的成果。已 abort 的检查点不能假装完成，须重新确认当前目标的重启或终止。
- 只有确认不再继续流程时才归档/标记当前检查点为终止，不擅自删掉恢复记录。脚本仅直接支持进行中流程 resume；特殊重启由模型核实后维护检查点或重新建立计划。
- 工具异常导致状态落盘失败时，不猜测是否已推送；查看本地和 origin 的实际 SHA、merge 状态，再修复检查点。

source stash 的恢复：所有目标结束后，需要切回其所属分支，确认没有其他冲突和修改，再对具体 stash apply --index，核对后 drop。这一步保留暂存状态；恢复失败保留 stash 并报告，不将来源修改恢复到最后目标分支。

## Cherry-pick

用户明确给定少量提交时先列提交及顺序，确认它们属于预期来源。分别对 B/C fetch 和同步检查，再 cherry-pick 明确 SHA。冲突时保存提交序列和目标检查点，等待用户处理后检查 CHERRY_PICK_HEAD、index 和 marker，再 continue；不要把它当成整分支 merge。不自动 cherry-pick merge commit，须确认 mainline。

项目 pnpm 入口需要交互时保持合并检查点，使用 resume --interactive；仍须保留固定来源、message 和冲突检查。不得因为框架提交器需要问答就自动切换到 Git 提交。

## 同步与业务合并的边界

A 合并到 B/C 是用户明确要求的业务合并，可产生约定的 chore(merge) 提交。每个目标必须先通过统一远程门禁；目标落后时先停下来，让用户本次处理更新，不先提交业务 merge 再 pull 补救。

推送调用共用 publish，重新 fetch 并确认 origin/upstream 更新已在本地，固定来源 SHA；出现新远程提交就暂停，不自动生成第二个远程整合 merge。完成 B 后 C 失败，仍保留 B 结果。

upstream 的普通同步只快进。明确批准的 upstream 合并检查点会记录 merge_authorized；旧检查点不能自动沿用为本次合并授权。
