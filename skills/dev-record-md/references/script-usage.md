# 脚本使用与回退

## 适用范围

`scripts/doc_sync.py` 使用 Python 3.10+ 标准库，处理本地 `.md` 文件。模型负责判断已确认变化、任务范围、文档用途和绑定状态；脚本只负责确定性保存和撤销，不自行发现或切换文档。

所有命令显式传入绝对 `--project` 路径，作为备份命名空间。外部 Obsidian 文档仍使用当前开发项目的路径；同一任务保持一致。目标也必须为绝对路径。使用当前技能中的脚本绝对路径，不依赖工作目录。

README 是否允许修改、目标是否停止记录，均由调用方遵守 SKILL.md 判断；脚本不能根据一个文件路径推断用户授权。

## 读取、预览与保存

以下 PowerShell 示例中，路径请替换为实际位置：

```powershell
python '<skill路径>/scripts/doc_sync.py' apply --project 'D:/Projects/example' --plan 'D:/Temp/change-plan.json'
```

上述为已有明确基线与记录授权时的日常唯一保存入口，不先额外运行 snapshot/preview。首次绑定或相关原文不在上下文时才读取：

```powershell
python '<skill路径>/scripts/doc_sync.py' snapshot --project 'D:/Projects/example' --target 'D:/Notes/功能.md'
# 仅检查元数据，不返回正文
python '<skill路径>/scripts/doc_sync.py' snapshot --project 'D:/Projects/example' --target 'D:/Notes/功能.md' --output summary
```

用户要求修改前审核时，先 preview；这时预览与保存分别执行是必要流程，不为提速跳过：

```powershell
python '<skill路径>/scripts/doc_sync.py' preview --project 'D:/Projects/example' --plan 'D:/Temp/change-plan.json'
```

`snapshot` 返回目标路径、存在状态、SHA-256 基线、编码、换行和正文。计划文件由文件工具写成 UTF-8 JSON，不拼接 Markdown 到命令行：

```json
{
  "target": "D:/Notes/功能.md",
  "baseline_sha256": "snapshot 返回的哈希",
  "edits": [
    {"old": "- 切换筛选后清空已选项。", "new": "- 切换筛选后保留有效已选项。"}
  ]
}
```

所有替换均定位于同一基线，必须唯一匹配且不重叠。新增条目应包含已有标题或相邻内容作为锚点；不支持空锚点追加。需求条目、受影响的验收标准和变更日志一起提交，避免一次对话生成多份备份。

新建文档仅在用户同意创建后使用：

```json
{
  "target": "D:/Notes/新功能.md",
  "baseline_sha256": null,
  "create": "# 新功能\n\n## 说明\n"
}
```

已有文档不能使用 `create` 全文替换。新目标的父目录必须已存在，脚本不创建文档父目录。没有字节变化时返回 `unchanged`，不生成备份。

默认支持 UTF-8、UTF-8 BOM 和带 BOM 的 UTF-16。非 UTF 文档读取时显式传入 `snapshot --encoding gb18030`，计划同时填写 `"encoding": "gb18030"`。解码必须能原样编码回原始字节；无法可靠识别时停止。CRLF/CR 文档会将计划中的换行转换为原样式；混合换行文档使用精确原文锚点，不统一格式。

`preview` 不写目标或备份。`apply` 保存并校验备份后再修改，回读验证通过才返回 `applied`、`change_id` 和局部 diff。退出码非零或 `status: error` 时，不报告已同步。成功结果含 verified、baseline_sha256、after_sha256、edit_count、encoding、newline 与 created；模型据 diff 或已知计划核对变化是否覆盖本轮要求、存在语义矛盾或误记确认状态，正常情况不再额外全文回读。下一轮基线可使用上次 after_sha256，但脚本会重新读取并比较真实文件；未知或冲突时必须重新读取。

## 备份与清理

备份固定放在**执行脚本所属 skill 的 `backups/` 文件夹**，不放到项目或笔记库：

```text
backups/<项目路径哈希>/<文档路径哈希>/<变更编号>.json
```

每份记录保存原始字节、写入后字节、前后哈希、局部修改、时间与状态，包含撤销操作自身的备份。不同项目和文档隔离；不使用文件名判断归属。

每次完成写入后清理该文档历史，默认同时满足：

- 最多最近 5 次备份；
- 除最新一次外，超过 30 天的备份清理；
- 始终保留最新一次，即使已超过 30 天。

失败记录也占保留次数；发生写入失败后尽可能执行同样清理。保留上限按每份文档计算，项目/文档数量增加仍会增加总容量。未访问的文档没有后台定时清理；可按目标显式运行 `cleanup`。备份损坏或无法删除时跳过并报告，不删除未识别文件；因此清理受阻时可能暂时超过限额。清理失败不会把已验证成功的文档误报为保存失败。

```powershell
python '<skill路径>/scripts/doc_sync.py' history --project 'D:/Projects/example' --target 'D:/Notes/功能.md'
python '<skill路径>/scripts/doc_sync.py' cleanup --project 'D:/Projects/example' --target 'D:/Notes/功能.md'
```

备份包含文档内容，目录应与需求文档一样受到保护。技能内 `.gitignore` 排除 `backups/`，避免版本管理提交运行数据。迁移技能且要保留撤销历史时，同时迁移备份目录。

## 撤销与恢复

用户请求撤销时，先根据目标和变更编号执行预览：

```powershell
python '<skill路径>/scripts/doc_sync.py' rollback --project 'D:/Projects/example' --target 'D:/Notes/功能.md' --change-id '<编号>'
# 用户已经授权撤销且预览符合要求时保存
python '<skill路径>/scripts/doc_sync.py' rollback --project 'D:/Projects/example' --target 'D:/Notes/功能.md' --change-id '<编号>' --apply
```

当前内容仍匹配该次写入后的哈希时，恢复修改前原始字节；撤销也会生成自己的变更编号，可按同样方式撤销这次撤销。

出现后续修改时拒绝整份恢复。使用 `--partial` 根据保存前后的差异生成完整变更行的反向修改，确认唯一匹配且保留用户新内容后，再用 `--partial --apply` 保存。变更行已被用户改写、匹配不唯一、反向锚点为空（例如原操作删除了整行）时拒绝自动局部撤销，改为人工审核局部 diff。预览后如果文档继续变化，重新预览；不能沿用旧 diff 宣称当前结果已经审核。

撤销新建文件意味着删除，需要用户明确要求删除，并传入 `--allow-delete`；文件已出现后续修改时不能直接删除。备份已经清理则明确告知无法自动恢复，不猜测旧内容。

写入失败后，只有目标仍精确匹配本次写入字节时才自动恢复；若其他编辑器又保存了新内容，保留新内容并报告冲突。`prepared`（可能中断）、`failed`、`conflict`、`recovery_failed` 记录不能直接使用普通 rollback，须检查历史记录与当前哈希，基于备份生成待审核的修复计划；`restored` 表示失败后已恢复。

锁仅协调本脚本，不能锁住其他编辑器。原子替换避免半份文件，但无法消除最终哈希检查与替换之间的并发窗口，也不提供跨文档事务。多文档分别报告成功、失败和变更编号，不自动撤销其他已成功文档。

## 脚本不可用时的降级

- Python 不可用或脚本无法启动：可用普通文件工具完成同等基线检查、在当前 skill `backups/` 保存可恢复原始内容、局部写入并回读验证；没有同等保障则仅输出待写入 diff。
- 备份目录不可写：停止保存，不静默换到项目或其他目录；走可用的正式权限流程，仍受阻则保留待写入变化。
- 编码无法识别、基线变化、匹配冲突：重新读取并调整计划；不能强行覆盖、猜测编码或无限重试。
- 存在 `.lock`：检查是否仍有操作运行。只有确认已中断时才移除该文档的锁，不自动破解。
- 退出记录或切换到 B：A 的待写入内容与变更编号保持关联 A；不得改计划目标后写入 B。

降级保存若无法生成脚本可识别的完整记录，明确说明该次撤销需使用手动备份恢复，不能承诺 `history/rollback` 可用。

## 摘要输出与计时

```powershell
python '<skill路径>/scripts/doc_sync.py' apply --project 'D:/Projects/example' --plan 'D:/Temp/change-plan.json' --output summary
```

摘要模式不计算或返回 diff，不包含完整正文，仍执行相同的哈希、备份和写后验证。静默记录、新建文档不需展示全文时使用；默认 apply 保留 diff 输出。无变化时不生成备份或 diff。已经批准的 rollback --apply 也可用 --output summary；撤销预览始终提供 diff，保留审核行为。

正常 CLI 结果和常规错误包含 timings，total_ms 是脚本执行耗时，stages_ms 包括 read、plan、backup、backup_verify、pre_write_check、write、verify、cleanup、diff（实际执行时才出现）。backup 包括保存初始备份与更新备份状态，清理仍逐文档保留最近 5 次/30 天且至少一次。没有新增备份索引格式，原有备份可继续撤销。

计时不含模型思考、工具启动和审批等待。若脚本很快而整轮很慢，先检查重复扫描、全文输出、临时包装脚本和工具往返。无需用户每轮额外运行测速或测试。JSON 输出统一 UTF-8，避免 Windows 本地编码造成解析失败。
