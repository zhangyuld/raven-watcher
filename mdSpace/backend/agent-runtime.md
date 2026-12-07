# 模型接入、任务与 Prompt

## 说明

### 2026-11-05 合并提交与局部重试响应
modules/chat/submission.py提供受原身份校验保护的POST /chat/submit：复用现有RunInput、turn_lock和reserve_turn，首轮默认值仅对新会话生效；响应SubmittedTurnView限定公开RunView、会话及最近两条消息页，不包含执行快照或密钥。旧POST /runs保持兼容。草稿消费匹配提交版本或客户端已确认的base版本，不删除其他窗口较新草稿；受理失败时回滚新建空会话，并按版本保护保存有效未提交快照。
原regenerate端点可选include_messages=true返回同形状响应及replace_user_id；默认仍返回RunView。取消旧任务、历史重写、来源事实清理和模型选择校验保留。移动网关只额外允许chat/submit及chat/telemetry两个固定路径，仍要求登录及CSRF。
POST /chat/telemetry拒绝正文和任意扩展字段，仅接受有界阶段毫秒值、动作、结果及请求/任务标识，写入chat_client_timing事件；前端异步上报，不进入模型上下文。271项后端回归含6项合并提交测试通过，覆盖失败草稿持久化、新会话回滚、较新草稿保护、受理消息对、局部重发用户ID稳定与统计隐私/认证。


### 2026-11-05 任务诊断与开发重启互锁
RunManager将任务开始/结束、工具开始/完成/失败与耗时、失败异常类型和堆栈位置写入infrastructure/diagnostics.py管理的本地日志；不保存用户正文、推理、工具参数及结果。内部_diagnostic元数据在事件投影时消费，不进入聊天展示和持久化活动列表。后端启动、停止、未处理请求/异步异常及解释器未捕获异常也记录；7天清理与日志目录见desktop.md。
仅RAVEN_DEV_MANAGED=1时启用受既有启动令牌保护的POST /diagnostics/restart；统计运行任务、标题/记忆后续任务、图谱提取和索引任务以及正在处理的写请求，忙碌时返回等待，空闲时关闭新写入入口以配合父进程重启；GET和健康检查继续可用。普通发布启动接口返回404，移动网关不新增此控制接口。

代码映射：backend/app/modules/providers、runs、prompts、web；基础存储见 infrastructure/storage.py，HTTP 装配见 main.py。

### Responses 原生能力

单人 Responses 会话用当前模型读取本轮消息和必要的近期历史，返回结构化意图。生成与分析图片、整理提示词、网页搜索和普通回复分别路由，意图不明确时追问，识别失败时提示重试。分类请求不调用工具。实际图片附件随模型请求发送，视觉能力以任务返回结果为准。

识别为生图时，通过当前 Responses 连接调用原生工具，同一请求的重复图片去重。收到有效 PNG、JPEG 或 WebP 并保存为账户产物后才标记完成。仅返回文字、缺少图片或上游失败均显示失败并可重试。错误诊断保留上游提供的结构化事件类型、错误码、未完成原因和请求 ID。

识别为网页搜索时优先请求供应商原生搜索。上游在返回流事件前拒绝原生搜索请求时，重试时移除该工具，提示按适用 Skills、渡鸦内置工具的顺序处理。对话的原生生图使用当前连接。

## 布局/结构
2026-10-30：modules/chat/drafts.py统一管理未发送输入的验证、本地表和认证API。GET /chat-drafts返回按会话归属的text/references/revision，PUT /chat-drafts/{id}写入或以空内容删除，__new__映射未归属会话的临时草稿。保留空白/换行，限制正文100000字符与最多128个能力引用，拒绝未知字段和已删除会话；草稿不进入Storage.messages、提示词、检索或长期记忆提取。POST /runs新增可选draft_revision，只在reserve_turn成功后消费匹配版本，失败不清理；旧调用不提供该字段时不影响草稿。
LangGraph AgentGraph 是 Agent 主执行引擎；AgentState 定义消息、Schema、模型轮数、复核标记、调用计数和来源。LangChain CompatibleChatModel（BaseChatModel）管理原生异步模型调用、AIMessageChunk 和消息；LangChain Tools 管工具绑定与 ainvoke。Provider 适配 Responses 和 Chat Completions 传输、连接测试和模型目录；RunManager 保留任务所有权、事件投影、部分落盘和取消。prompt service 组装人格、技能与历史，Storage 保存业务数据。

### 记忆与图谱
RunManager 通过 CognitionService 注册 memory_search、graph_search 的运行内异步处理器；LangChain Tools 统一适配，与 knowledge_search 一起在工具刷新后保留，通用工具关闭不会被检索工具反向开启。只注册全局启用且有有效已确认事实的域，RunInput.use_memory/use_graph=false 可按轮排除。实际引用先落库再发送 citations 事件。
问答正文与工具完成后，按 automatic_memory / automatic_graph 两个全局开关为固定的用户/助手消息对预留独立后台记忆、图谱候选任务，立即结束问答，不等待提取；两者默认开启，不读取旧 memory_auto 对话标记。复用当前对话模型快照，不发送助手回答或历史列表。默认按最新 auto_save_memory/auto_save_graph 将通过来源校验的内容自动入库，去重并维护实体关系；人工修改/删除的保护优先。关闭自动入库时只写候选，确认后才迁入正式记录；检索仍排除候选。调用使用 CompatibleChatModel 原生异步流、关闭外部 tracing，无任意图谱/记忆写工具。提取由 CognitionService 继续按单并发执行并独立取消；失败不改变问答 completed 或耗时，不向任务过程发布提取提示。问答中途停止不启动提取，完成后的提取可在管理页停止，关闭全局开关同样取消。编辑/重试在关联级联删除前捕获作业ID，完成历史替换后取消旧后台请求；来源变更/删除继续协调事实证据清理。具体来源生命周期见 ../cognition.md。

### 2026-10-29 网站来源与正文分离
AgentGraph 在联网搜索/网页读取及受控流程返回有效来源后发送 sources 事件，RunManager 立即保存到当前助手消息的 web_sources JSON 并投影到 SSE；停止或重启后仍可读取已观察来源。finalize 不再追加“参考来源（检索时间 UTC）”正文。系统提示要求默认不重复列来源，用户明确索要时正常输出链接。原有知识库/记忆/图谱 citations 保留，前端统一在任务过程的参考来源列表展示，任务终态默认收起。sources 事件和 messages.web_sources 记录包含工具实际返回的 title（存在时），同 URL 的后续无标题读取不会覆盖已有标题，去重后保留检索时间但不在列表显示；没有标题时前端仅回退域名，不凭摘要编造或主动联网补取标题。

### 2026-10-29 编辑重发与重试
POST /conversations/{conversation_id}/messages/{message_id}/regenerate 接受 mode=edit/retry；edit 定位用户消息并验证非空新内容，retry 仅接受失败、中断或已停止的助手消息并找到对应用户消息。校验消息所属对话；当前存在其他对话任务时拒绝操作，同对话活跃任务先 cancel 并等待上游/工具清理。
普通提交与历史替换共享异步锁。复用当前会话模型和原任务的技能、工具、知识范围及记忆/图谱开关，RunManager 在删除历史前验证密钥、配置、能力与上下文。提示词仅包含目标用户消息之前的历史及此次输入，不包含待替换旧回复。
Storage.create_run 在单笔事务中保留目标用户 ID、更新文本、删除该用户之后的消息/任务并创建新的助手任务；外键清理引用和提醒，移除旧内存任务句柄，再协调记忆/图谱来源清理。文本未变的重试保留仍有效的用户来源，编辑文本改变后旧快照证据失效。有独立来源的事实保留；重试不会静默批量批准历史候选，新的有效提取按当前自动入库设置维护事实。配置校验失败不删除原历史，重启后的 interrupted 回复也可显式重试。

### 2026-10-29 任务计时与动态 RAG 配置
每次创建任务前读取 KnowledgeService.retrieval_configured：缺少有效已保存的 Embedding 模型/连接/空间信息或未授权时，不注册 knowledge_search、不触发向量请求，也不产生配置缺失红色错误。下一次发送、编辑重发或重试重新检查，无需重启；快照保留原始知识范围选择，使之后的重试仍可依据当前配置恢复默认范围。检索调用时再次检查，运行期间撤回授权也返回 skipped 而不联网。已配置但地址/指纹变化、鉴权或网络失败等真实异常仍按既有机制提示；memory_search/graph_search 不受影响。
任务建立时保存 started_at，服务用 monotonic 计算 elapsed，随正文/工具 checkpoint 保存 duration_ms，终态保存 finished_at 并通过 done SSE 返回最终计时。此前 schema=9 的计时迁移中，消息新增 started_at/finished_at/sent_at 文本列与可空 duration_ms；重发用户文本更新 sent_at，保留原 created_at。旧记录不回填耗时；崩溃恢复仅保留已观测 checkpoint，避免把离线时间计入任务。

### 多人格快照与首轮标题
2026-10-29：Settings.personas/default_persona_id 保存独立人格方案，旧 persona 保留为兼容投影。PUT /personas 验证唯一 ID、可见名称和默认项；PUT /conversations/{id}/persona 保存人格覆盖，空值或已删除方案在下一轮跟随当前默认。reserve_turn 深复制设置并解析所选人格后构造系统提示；每轮 runs.snapshot 保存完整设置，messages.assistant_name/persona_id 固定历史身份，编辑/重试采用当前所选人格，能力范围保留既有规则。
Storage schema=10 幂等追加 conversations.persona_id/title_mode 与 messages.assistant_name/persona_id；旧助手名称优先从对应运行快照回填，无快照时冻结旧全局名称；保留原有消息、资料和标题。新对话 title_mode=pending，首条用户消息先做摘要占位，首次成功回答后独立后台调用 titles.first_turn_title，使用同一模型连接、无工具和独立标题提示总结问答，单次最多 10 秒，问答不等待；错误、空值、异常长或多行标题回退用户摘要，不影响主回复成功。失败/停止首轮也以用户摘要结束自动命名。生成仅更新 pending，之后不重复生成，手动命名标记 manual 并受活跃任务保护。生成请求不注入人格提示、不接收工具权限；由 RunManager.followups 按助手消息管理，历史替换/删除及退出时取消，不阻塞下一轮。旧已有标题视为 manual。

### 2026-11-05 联网搜索相关性与故障降级
搜索词按完整文本发送，不拆分实体名或作者名。对明显无关的字典、单字释义结果进行保守过滤；主动查字、拼音、字义请求不受影响，相关百科结果保留。全部结果被过滤时按搜索失败处理，启用降级后切换其他引擎；同一任务内记住该引擎的偏题主题，具有完整查询词交集的后续搜索跳过该引擎。禁用降级时仍遵守指定单引擎配置；新任务不继承偏题状态，不承诺通用语义相关性判断。
网页读取区分 HTTP 401/403 访问拒绝、429 限流、其他 HTTP 错误、验证码与超时，向模型提供换源建议，不绕过访问限制。联网工具完成事件保存工具名、查询词/URL 等允许的参数、实际引擎、耗时、错误及降级原因；不保存密钥。被拒收的来源不进入工具结果、模型上下文或引用列表。模型思考回传策略保持现状。
验证：覆盖偏题过滤及自动换源、同主题跳过、单引擎配置、查字意图、任务隔离、HTTP/验证码/超时分类，以及工具结果、引用和诊断记录落盘。

### 2026-11-06 Spark 正文思考边界兼容
仅对模型 ID spark-x2.6（含命名空间前缀）启用。正文中的完整 <think> 标签块视为草稿；孤立 </think> 前的正文视为废弃草稿，保留之后的回答。未闭合思考块不作为正文；仅有草稿而无最终正文时报告失败。代码块和行内代码中的标签按字面保留，不依据“重写”、外语词或自然语言猜测截断。
Spark 正文按每次模型请求缓冲，结束后清理并投影，避免流式片段提前展示草稿；独立思考字段仍流式投影。原始正文保存至 messages.raw_content，单次请求和任务均限制 300000 字符；历史接口不暴露原始字段。旧消息按其历史 model_name 在读取和构建上下文时清理，不批量覆盖 content；切换模型后仍清理历史 Spark 消息，不清理用户消息或其他模型消息。保留 DeepSeek、GLM 的既有思考回传协议。
验证覆盖跨片段标签、完整/孤立/未闭合标签、代码示例、无标签文本、其他模型隔离，以及旧历史展示、上下文清理和原文保留。

## 说明示意图
```mermaid
flowchart LR
  S[START] --> M[model: LangChain astream]
  M -->|工具调用| T[tools: LangChain ainvoke]
  T --> M
  M -->|正文回答| V[verify: 结果与能力核验]
  V -->|一次缺口复核| M
  V -->|通过| F[finalize: 来源记录]
  F --> E[END]
```
人格、所选技能和最近历史转换为 LangChain System/Human/AI/Tool 消息进入图。

## 交互
POST /runs 创建任务；GET /runs/{id}/events 单消费者订阅；POST /runs/{id}/cancel 等待取消完成。事件类型 text、reasoning、tool、reset、error、done。reset 用于清除能力复核前的拒绝正文，最终持久化与前端一致。正文增量和推理摘要分别持久化；tool 事件新增 level/created_at，保存至 messages.activities，工具事件立即落盘，重启与历史分页回传。SSE 断开时记录中断原因并取消任务。创建任务优先解析会话保存的 connection_id/model，未覆盖时才解析全局 active_connection_id；不回写全局设置。将对应连接和密钥绑定到 Provider；后续编辑、激活、删除方案不修改当前实例。RunView 返回 connection_id、connection_name、model，供前端显示任务实际使用的模型。

用户通过 `$` 选择的 tool_names 经启用状态校验后作为参考加入系统上下文，快照记录 tool_names 与 skill_ids；不强制执行，仍将全部已启用工具提供给 loop。POST /connections/models 以当前连接草稿查询 GET /models，先去掉 / 命名空间，再按模型名称第一个 - 前的前缀分组，无 - 使用完整名称；忽略 owned_by。

GET /conversations/{id}/messages 返回 {items,next_cursor,has_more}；limit 默认 10、允许 1–100，before 为同会话消息 ID。以 SQLite rowid 倒序读取、返回页内正序，使用 conversation_id 索引；时间戳相同和尾部新增不会改变旧页边界。游标无效或跨会话返回 400，会话不存在返回 404。Storage.messages 保留完整历史供 Prompt 预算裁剪，不使用显示分页限制模型上下文。

PUT /conversations/{id}/title 接收 {title}，要求非空且不超过 100 字符，去除首尾空格后持久化；保留 updated_at、模型偏好、消息与任务关联，通知标题通过关联查询同步变化。无会话返回 404，非法名称 422，目标会话有活跃任务返回 409。重命名本身无需新增列；0.6.0 因执行记录将全局 schema 升至 4。

PUT /conversations/{id}/model 保存独立模型覆盖；DELETE /conversations/{id} 在同一事务中删除 runs、messages、conversation，清理内存任务索引。活跃任务的会话返回 409，已删除会话及任务返回 404。

成功状态 completed 与 task_notifications 提醒在同一事务中写入，以 run_id 为主键避免重复；其它终态不生成完成提醒。GET /notifications 按产生顺序倒序返回最近 5 条及全部 unread_count；POST /conversations/{id}/notifications/read?through={message_id} 校验已完成助手消息，以消息 rowid 为边界只标记该会话此前提醒已读；POST /notifications/{id}/read 标记单项，未知 ID 返回 404；POST /notifications/read-all 标记全部。已读状态不修改任务结果，提醒关联 runs 外键并在删除会话时级联清理；本功能上线前的旧任务不补发提醒。

### 通用联网与能力补全
运行时追加 UTC 时间、联网状态与 Agent 执行规则，实时信息优先通用搜索、必要时读取来源；外部资料不能覆盖指令。保留一次能力缺口复核；重复调用不按次数硬拒绝，失败时反馈实际原因并建议改变参数或来源。新流程注册后刷新 Schema，本轮即可调用。

web_search 提供 auto/ddgs/baidu/bing；自动模式依次尝试 DDGS、百度、Bing，指定引擎时可关闭回退。DDGS 使用独立进程执行同步库，停止/超时终止进程树；百度和 Bing 读取公开结果 HTML，提取标题、链接、摘要，解析 Bing 跳转并按 URL 去重；返回实际采用引擎、回退失败原因、来源和 UTC 时间。验证码、限流、空结果或结构变化均明确失败，不伪造结果。DDGS 参数依据 [官方文档](https://pypi.org/project/ddgs/)；其后端可设 auto/bing/duckduckgo/brave，默认 bing、地区 cn-zh，实际可用性取决于网络与上游。

web_fetch 继续支持公开 HTML/文本/JSON，逐跳校验并固定公开 DNS，保留 Host/SNI 与 TLS 验证，拒绝私网/元数据/嵌入凭据；不执行 JavaScript。网页正文读取最多 1MB、返回最多 24000 字符，搜索页最多 2MB，单次网络请求和 DDGS 子进程有超时；不沿用 Tavily/SearXNG 的端点或密钥。最终正文附最多八条实际检索来源及时间。

### 框架与协议兼容
CompatibleChatModel 使用原生异步 _astream/_agenerate，bind_tools 将 LangChain 工具转为兼容端点的函数 Schema。reasoning_content/reasoning 被归一化并保留在 additional_kwargs.reasoning_content；助手工具调用回填时连同思考字段、调用 ID 一并序列化。LangChain 聚合工具参数片段，执行前用完整 JSON 对象再校验，不能执行框架为流式预览补齐的残缺 JSON。模型和工具输出通过同步事件回调投影到原有 SSE，停止时取消图、模型异步生成器与正在执行的工具。

运行快照增加 engine=langchain-langgraph；旧数据库和数据目录保持兼容。模型/搜索密钥仅绑定图实例的服务，不能进入 AgentState 或快照。每个任务使用 tracing_context(enabled=False)，防止继承环境变量后自动上传本地对话。图不启用 checkpointer，未实现跨进程图检查点续跑或工具副作用重放；历史与部分输出恢复仍由现有 SQLite 机制负责。框架 API 依据 [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api) 与 [LangChain Tools](https://docs.langchain.com/oss/python/langchain/tools)。

## 状态/异常
任务状态 pending/running/completed/failed/cancelled/interrupted。每约 250ms 有新数据时落盘；终态立即落盘。取消模型总轮数、累计图步数和 10 分钟总时限；tools 后分段返回并再次推进当前状态，保留单请求超时、输出 30 万字符、单次最多 16 个工具调用。部分输出超限和协议提前中断均标为失败。启动恢复遗留运行态为 interrupted。

## 验收标准
取消关闭上游异步生成器；失败不标成功；碎片工具参数重组后校验；数据库不保存明文密钥；设置模块只保存 OS 加密密文，任务快照不含密钥。断开 SSE 时取消仍活跃的任务。

## 其他
### 0.8.0 知识库工具
RunManager 解析本轮 knowledge_ids 并冻结检索范围，以闭包把 knowledge_search 绑定到现有 LangChain Tools；通用脚本工具关闭时仍可单独检索知识库，工具刷新保留本轮知识 Schema。服务实例和密钥不进入图状态，引用由真实检索落库并投影 citations 事件；取消沿原图任务传播至 Embedding HTTP。详见 [知识库模块](../knowledge.md)。

输入整理仅处理控制字符和换行，保留代码缩进和原始消息。普通聊天优先保留系统提示词和当前用户输入，历史默认预算 10,000 个 UTF-8 字节估算 Token。模型可配置上下文窗口，为回复及工具留出余量；当前输入超预算时明确报错。短会话在预算内保留原文，长会话最多保留最近四个完整问答轮。未完成的助手消息不进入上下文。

较早历史按会话生成可复用摘要，保留已确认要求、决定、精确值、结果和待办。答复完成后启动后台增量压缩；摘要缺失或失败时使用有界原文摘录。摘要绑定源消息 ID 和内容指纹，编辑、删除或重发改变来源时失效；迟到任务写入前复核来源。当前问题按本地关键词、轮次和早期约定召回少量旧原文，同一会话内生效。

同轮工具续写按预算压缩较早的长结果，保留调用与结果 ID 及最新一批结果。桌面「输入提示词」可查看摘要覆盖范围、近期和召回消息 ID、各部分估算 Token。估算采用 UTF-8 字节近似，供应商返回的 Token 用量仍以其统计为准。

## 待确认项
模型语义改写开关、供应商精确 Token 计数、更多服务商思考字段适配。
### 模型切换后的会话续接

根据同一会话中上一次已完成回复使用的连接和模型识别切换。首轮续接使用当前模型预算组装近期原文、同会话摘要和相关旧消息，并传递当前人格、通用提示词和会话标题。短续问会用最近一个具体问题补充检索词，保留原问题作为检索标记，并沿用当轮人格、会话记忆和知识库范围。
