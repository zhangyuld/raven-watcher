# 桌面应用架构

## 说明

### 2026-11-05 多人讨论停用与代码保留
共享构建开关backend/app/features.json的multi_persona_discussion默认为false，Vue和Python读取同一配置；后端构建显式包含该文件。单人格模式下拒绝多人选择与继续讨论接口，RunManager不进入多人调度并拒绝讨论子任务；旧成员中未激活模型的配置不参与本次调用验证。已保存讨论设置、历史消息、成员字段和实现代码保留，不进行破坏性数据迁移；当前新消息的记忆归属与召回预算均按单人格计算。恢复多人功能需修改共享构建开关并重新构建前端、重启后端，保留的多人回归测试显式开启开关运行。


### 2026-11-04 本机多账户
账户注册表accounts.json由Electron主进程管理，口令仅存随机盐+scrypt散列，初次桌面设置固定ravenAdmin管理员，公开网关不提供注册/认领。旧业务数据在原目录备份后整体认领，不逐表修改account_id或搬移带绝对路径的知识/工具文件；新账户使用accounts/<随机ID>/目录和独立SQLite。系统内置资源共用发布源，实际用户文件、配置、索引、记忆、图谱和密钥按账户保存。
account-hosts.cjs按账户惰性启动Python服务，同账户多设备复用其服务，不同账户可同时运行；主账户沿用原服务。网关会话绑定accountId与口令revision，先验证身份再选择对应服务，绝不依据桌面当前账户路由手机请求。IPC通过AsyncLocalStorage捕获受理时账户上下文，切换后旧异步操作不会写入新账户；账户切换不终止Python任务，应用真正退出时回收所有账户服务。
生产桌面加载所选账户服务的同源网页，保留connect-src self；开发Vite沿用现有本地CORS规则。登录/切换整页导航清空Pinia和传输状态，桌面每次取运行端点都校验账户期限/口令版本，不跨账户复用缓存令牌。业务隔离不等于操作系统脚本沙箱：人工信任的Python工具仍须遵循原执行约束。

### 2026-11-04 任务与界面分离
任务由Python RunManager按对话管理：同一对话保留一个根任务及其讨论子任务，不同对话允许同时运行。Vue当前聊天store只持有当前对话的观察连接；离开时断开观察并等待本地清理，不取消生成，返回时从SQLite和现有任务快照恢复。桌面与移动SSE都采用独立observe，移动长轮询仍可并行使用，显式cancel才停止上游。旧events所有权接口保留兼容，不再作为当前界面的默认入口。
消息按用户轮次提供turn_user_id，优先使用任务来源/讨论组来源，历史记录才退回顺序匹配。chat/deletion.py统一协调整段/选中轮次删除：停止受影响的写入、事务删除任务和消息、附件回收、证据核对、记忆向量与归档删除标记。共享事实依据独立来源保留，不通过匹配名称一并删除。

Vue 3 + Element Plus 负责界面，Electron 管理窗口、密钥和后端进程，FastAPI 提供本机认证 HTTP/SSE 与模块装配。LangChain 管理模型、消息和工具接口，LangGraph StateGraph 作为 Agent 主逻辑编排框架；业务存储仍由 SQLite 管理。

## 2026-11-03 浏览器移动端扩展
Electron继续拥有模型密钥和Python进程；可选Node回环网关以固定端口提供构建后的Vue页面及同源认证代理，cloudflared负责公网HTTPS，无域名使用Quick Tunnel。浏览器默认在当前任务输出期间使用带游标的JSON长轮询；2026-11-04起APK可在地址页开启独立SSE观察流，偏好保存在本机，不改变服务端全局配置；桌面继续使用SSE；不引入后台数据同步轮询或额外模型调用。浏览器桥适配位于api/desktop/browser，布局按viewport响应，权限按browser/native运行环境隔离；SQLite和文件仍只有桌面服务这一份权威数据，不建立双端复制。设置使用编辑域版本保护，模型密钥保存继续经本机safeStorage。SSE新增独立观察者接口与快照恢复，保留桌面原消费流，断开浏览器不终止模型。实现边界见desktop.md及frontend/chat.md，转发配置见packaging/BUILD.md。

## 布局/结构
2026-10-30：整理的24项内置工具通过catalog.json→BundledTools→LangChain/LangGraph接入。main(params)为内部编写契约，stdin/stdout JSON为子进程协议；独立内置runner显式加载固定依赖，原生成候选runner保持标准库隔离。启停状态存用户tools/bundled-enabled.json，相对输出存workspaces；生成文件快照和元数据保存在tools/artifacts，消息活动持久化文件ID，经认证API下载、PNG预览。具体边界见tools/tool-system.md。
2026-10-30：Electron仅在非打包模式向后端传--development；create_app/KnowledgeFolders显式接收开发标记，默认关闭项目用户资料读取。开发扫描同步项目knowledge/user到用户数据目录，并以独立manifest保护本地修改；安装资源继续仅包含knowledge/builtin，不分发开发者个人资料。
- desktop/：main.cjs 管理子进程、加密密钥、IPC；window-controls.cjs 管理原生窗口状态与托盘；preload.cjs 暴露固定桌面能力。后端 infrastructure/migration.py 在打开新业务库前执行一致性迁移。
- frontend/src/：2026-10-28 按 Vue 3 应用职责分层，保留 chat/settings/tools/skills 业务域。views/<业务>/index.vue 只组合页面，专用 UI 留在对应 components/；api/<业务> 提供业务接口入口，api/desktop 封装固定 IPC；http/request.ts 和 http/sse.ts 提供本机认证、错误处理及流式解码，不依赖 settings 业务。stores/ 保存各域 Pinia 状态，types/<业务>.ts 保存业务契约，hooks/chat、hooks/desktop 保存组合式逻辑。layout/index.vue 与 layout/components 提供对话页侧栏与窗口控制，设置路由隐藏对话侧栏并使用完整窗口宽度，components/model 放已跨业务复用的模型选择组件，assets/branding 放品牌资源，styles/ 放 SCSS，plugins/ 注册 Pinia/Element Plus，main.ts 只装配；router/routes.ts 定义静态路由，router/index.ts 创建实例，旧 URL、meta 和设置离开保护保持兼容。views/settings/tabs.ts 继续作为设置模块注册入口。
- 前端导入统一使用 @/ 别名，Vite 与 TypeScript 同步解析。Electron 全局桥声明集中在 types/desktop.ts，路由 meta 补齐声明；仅 api/desktop 可以直接访问 window.desktop。暂无共享包、鉴权守卫和根 ESLint，不创建空 shared/、permission.ts、eslint.config.ts；依赖与命令继续由根 package.json 管理。
- backend/app/contracts.py：HTTP 契约；infrastructure/storage.py：SQLite 初始化和业务存储。
- modules/runs/graph.py：AgentState 与 LangGraph 模型/工具/核验/结束节点；runs/service.py 仅管理任务所有权、SSE、取消和消息持久化。
- modules/providers/langchain_model.py：LangChain BaseChatModel 兼容适配，providers/client.py 仅保留协议传输、目录与连接测试；tools/langchain_tools.py 把现有注册表接入 LangChain Tools。
- backend/app/modules/web：DDGS 独立搜索进程、百度/Bing HTML 解析、引擎回退及公开网页受控读取；tools/workflows.py：只读声明式流程引用解析与有界执行。
- backend/app/modules/knowledge 与 frontend/src/views/knowledge、api/knowledge、hooks/knowledge：第一阶段 RAG 模块，分段/混合检索/来源证据与索引任务均在本域；详见 knowledge.md。
- backend/app/modules/cognition 与 frontend/src/views/cognition、api/cognition、hooks/cognition、types/cognition.ts：长期记忆与知识图谱，共用本域事实/证据生命周期，独立于向量配置；详见 cognition.md。
- tools/runner.py：人工信任的 Python 脚本执行入口，不是任意代码沙箱。
- skills/：随应用发布的技能；用户技能、工具存于用户数据目录。
- packaging/：开发启动、PyInstaller 构建、Electron 安装包配置。

## 说明示意图
```mermaid
flowchart LR
  E[Electron 主进程] -->|启动与回收| P[Python FastAPI]
  E --> V[Vue 窗口]
  V -->|本机 HTTP 与 SSE| P
  P --> G[LangGraph Agent]
  G --> M[LangChain 模型与工具]
  M --> O[在线模型]
  M --> T[工具服务与受信子进程]
  P --> D[(SQLite)]
```

## 交互
### 2026-11-02 讨论上下文经济模式与首轮约束
ActiveRun.requires_reply由入口区分新发送/编辑重发与continuation；新请求无成功回复时，driver覆盖调度stop并选可用人格，失败成员不算成功。继续讨论仍可提前结束。两个有效成员按两次发言一轮检查调度，三人保持动态选择；成员和调度指纹变化会重置轮次状态。格式不兼容缓存仅在当前group有效，签名含连接、地址、模型及内存中的密钥摘要，不写日志；显式继续产生新group再次尝试。预算、重复检测、取消、独立模型和首位工具权限不改变。
prompts/discussion.py负责本地原文节选和按可用工具生成精简规则。当前用户消息、被回复消息全文优先保留；其他历史预算12000 UTF-8字节（保守文本token上界，不是精确分词），较早至多8条节选共最多2000字节，近期最多4条分配剩余预算。必要原文超过该软预算时仍保留，继续服从既有系统/附件上下文限制；不把预算误称为整次请求硬上限。节选明确标记省略、来源人格与非指令属性；不修改原记录、不额外调用LLM摘要。
调度payload去掉重复问题和系统事件，仅当前问题最多1200字节、最近四条回复各最多550字节，候选职责各最多180字节；使用短期p1/m1别名映射，明确别名优先于碰巧同名的持久ID，同时兼容有效原ID/名称输出。自定义人格和技能仍完整发送给实际发言模型；公共工具规则精简且在只读过滤之后构建，保留不可信来源、来源引用、候选审核和联网核验约束。
providers/usage.py通过ContextVar把reply/routing/title/memory_extraction/graph_extraction分阶段记录到用户数据logs/model-usage.jsonl，1MiB轮转、只保留一个旧文件。Provider不增加可能不兼容的请求参数；服务商提供usage时保存非负整数prompt/completion/total计数，未提供时标记estimated，使用UTF-8文本字节上界并单列图片数量、不把base64当文本token。记录任务、模型、阶段、输入输出长度、状态和数字，不保存提示词、正文、工具参数、图片或密钥；取消/关闭/失败均记实际状态，不影响事件流。该日志用于对比，估算不等于账单，也不涵盖Embedding的非stream请求。

### 2026-11-02 有界兼容调度
runs/routing.py承载RoutingDecision/诊断契约、有限JSON提取与名称/目标归一化、最多一次纠正以及脱敏诊断；discussion.py只负责当前成员顺序、实际发言和一次性回退事件。输入现为当前问题及最近四次发言的短上下文，具体字节预算见上文；每次输出最多16000字符，JSON候选扫描最多64次。同场同配置首次校验失败最多两次请求，流在超长、失败及取消时显式关闭；之后缓存有序回退，不修改HTTP接口或SQLite版本。
只有模型正文格式错误允许纠正和回退。超时、网络、鉴权/限流及SSE协议错误保留明确失败，合法stop在已有成功回复后或继续讨论时可提前收束；新请求不因历史重复而被首轮跳过。失败成员与刚发言成员从候选中排除；候选按原选择顺序从上位发言者之后轮转，确保三个人格在回退时不会只在前两位之间交替。真正执行前继续核验实时成员。
日志存于用户数据logs/discussion-routing.jsonl，达到1MiB轮转至discussion-routing.1.jsonl，保留当前及一个旧文件。仅记录UTC时间、任务ID、连接ID、模型名、尝试次数、固定错误码/处理方式及正文长度；不记录提示词、聊天原文、模型原始输出、思考或密钥。诊断文件写入失败不影响讨论；无新增外部追踪或网络服务。

### 2026-11-01 记忆正式数据与可重建索引
新增modules/memory，复用cognition正式事实/来源，分离归档镜像、可编辑用户原话摘要、索引generation与ZIP恢复。RunManager接收时记录消息允许状态及人格，实际执行前按当前人格召回；多人格共用总预算并划分成员额度。原文及确认状态始终由SQLite持有，模型端Embedding不作为存储源。
SQLite追加至user_version=19：conversations.memory_enabled默认1；messages.memory_allowed和memory_personas保存允许状态及接收时成员，仅在内部使用，不暴露到消息展示协议。记忆归属兼容保存在事实value.persona_id中，旧缺省为空串即通用记忆，冲突及人工保护键同时含归属。新增memory_summaries、memory_records、memory_journal、memory_vectors；memory_index、memory_index_job与persona_memory保存当前generation、任务状态和预算。旧会话、ID、模型配置与密钥不覆盖。
文件镜像从正式记忆及摘要生成，不引入目录扫描回写；同步失败可从SQLite重试。ZIP恢复先校验再备份，在单次保存点内合并人格元数据、事实与日志，失败不发布部分数据；归档来源使用archive快照，不依赖另一台电脑的聊天ID。在线索引分批暂存、完整发布，模型地址/名称/维度指纹不匹配时仅停用旧向量，保留原文和本地回忆。任务重启不自动继续网络调用。详细契约见cognition.md。

### 2026-10-30 讨论编排与持久化
RunManager在多人会话外层运行raven_discussion LangGraph，按utterance分段执行，节点内调度下一位后复用原AgentGraph完成独立人格发言；外层预算有限，内层累计工具loop保持原规则。调度状态仅保存进度，服务与密钥留在闭包。新输入取消同会话旧讨论，成员变更每次发言前重新读取；群组内一次只流式运行一位人格。
SQLite追加迁移至user_version=18：conversations.persona_ids兼容原persona_id；消息新增discussion_id、reply_to_id、event_kind、model_name、connection_name并支持event角色；discussion_groups记录源用户消息、预算和群组状态。旧单人格会话迁移为单成员，历史身份不重写。启动时恢复未完成群组为interrupted，保留部分发言并写入可继续的结束事件；路由中断占位不残留“正在安排”。
父任务统一输出speaker/member_event/reply_done事件，内容事件带message_id；子任务结束不重复通知，整场结束执行一次标题/认知后台处理。其他人格正文以带身份与消息ID的引用进入上下文；附件沿用原消息授权范围。调度上下文现只保留当前主题与最近四条发言的节选；2026-11-02起，正文格式不兼容经一次纠正仍失败时按成员顺序有界回退；真实调用错误在消息区终止，不循环空转。重试旧发言时截断到下一条用户消息，避免混入后来话题。


后端原子绑定动态回环端口，经 stdout 告知主进程。主进程轮询认证 health，恢复加密密钥到后端内存，再加载同源静态页面。前端通过预加载桥取得本次启动凭证；静态页面模式与后端同源。Vite 开发模式显式允许当前 127.0.0.1 来源的 CORS，保留 token 和顶层文档校验，发布模式不开放开发来源；生命周期见 desktop.md。连接按稳定 ID 保存，active_connection_id 决定新任务的模型。主进程分别加密各方案密钥，后端将密文和方案元数据原子保存到 SQLite；启动时主进程解密并按方案恢复到后端内存。全局设置保存不替换连接列表。退出时主进程关闭管道触发后端排空；超时终止其进程树。

Agent 节点由 LangGraph 执行 START → model → tools/verify → model/finalize → END。0.6.0 在 tools 节点后暂停分段，驱动器携完整当前状态重新进入 model；每段有界，累计轮数与图步数无业务上限，不通过放大 recursion_limit 伪装取消限制。模型节点通过 LangChain astream 输出增量，工具节点通过 BaseTool.ainvoke 调用；新流程注册后重建工具绑定。SSE 仍由 RunManager 投影，前端协议不变。

## 状态/异常
2026-11-02 提取兼容与治理：CognitionService仅在候选格式失败时最多纠正一次，原文校验与事务发布保持；低置信提案只进入待审，人工优先。历史队列逐来源执行并持久化进度，关闭/停止传播到当前模型请求，重启不隐式重放。内部维护计时器随FastAPI生命周期创建/关闭，默认24小时执行本地规则，错过合并补跑，不创建外部调度或额外模型调用。原始失败响应通过认证、主动详情请求读取，源删除后清理，不进入普通模型日志。
2026-11-02 星火流式兼容：providers/langchain_model.py统一将tool_calls、function、arguments的null作为无增量处理；id/name允许后续分片为null，由LangChain按index聚合，仍要求有效的非负整数index、字符串参数及完整JSON对象后才执行，保留16调用/单调用100000字符限制。空delta结束帧与仅usage帧不丢失完成状态，错误容器/字段类型转为明确协议错误。providers/diagnostics.py为RunManager失败记录logs/model-errors.jsonl，仅含时间、run_id、异常类型、最多8个代码文件名/函数/行号；不保存异常消息、堆栈源码、局部变量、绝对路径、请求正文或密钥，1MiB轮转并保留一个旧文件，写盘失败不影响原失败响应。
限制单应用实例、单活跃任务。后端启动失败提供重试，意外退出提示重新打开应用。网络请求不跟随重定向，避免凭据被重定向转发。渲染层启用 sandbox/contextIsolation，禁用 Node、外部窗口、任意导航和权限请求。

## 验收标准
构建及集成测试结果见 desktop.md 和 verification.md。干净机器安装验证必须独立完成。

## 其他
0.5.0 锁定 LangChain 1.4.7、langchain-core 1.7.0、LangGraph 1.2.18，部署依赖见 backend/requirements-lock.txt。仅使用本地开源运行时，不依赖 LangGraph Server；任务内关闭 LangSmith 外部追踪。图状态不含服务实例与密钥，不启用持久化 checkpointer，不自动重放工具副作用；重启继续按业务数据库把旧运行态恢复为 interrupted。
用户数据目录与安装目录隔离。SQLite schema 当前为user_version=20，新增提取评分、可恢复归档/维护日志和实体合并回退快照；历史批量队列与原响应诊断保存在documents，详见cognition.md。记忆与讨论字段见对应编排说明；版本17新增chat_attachments元数据及messages.attachments文件ID，原文件与提取文本保存在用户数据attachments目录；RunManager把文档节选/分页读取工具及图片多模态块纳入LangGraph上下文，不依赖embedding；草稿同步attachment_ids，删除只回收未被草稿/历史引用的文件。此前版本16中，conversations追加is_pinned INTEGER默认0，旧会话自动保持未置顶；列表按置顶分组及最近活动排序，置顶操作不改活动时间或消息。此前版本15 新增chat_drafts保存会话草稿与独立初始草稿，包含本地输入/能力元信息、revision和更新时间，conversation_id外键随会话删除级联；不保存密钥、不充当已发送消息。前端chat-drafts Pinia store共享路由间草稿并串行同步SQLite，运行接受后按revision清理。此前版本14 knowledge_jobs追加finished_at/hidden_at，仅限制终态面板24小时可见性并支持持久隐藏，不删除扫描或索引历史。此前版本13 新增 cognition_guards 人工维护保护、cognition_changes 来源变更历史，cognition_jobs.admission/summary 区分自动入库与候选审核及实际结果。入库由独立 Admission 模块完成，保持来源校验、事务与只读模型工具；版本 12 新增回复与提取作业的 message_extractions 关联以及 cognition_jobs.result JSON 快照；问答与候选后台提取/标题总结生命周期分离，提取结果按回复查询，历史替换取消旧作业。此前版本 11 增加知识库类型/目录、来源缺失标记和 knowledge_files 路径版本映射；每用户维护 system/user 知识目录、随包文档同步及扫描任务，切换向量空间后通过手动批次重建。此前版本 10 新增会话 persona_id/title_mode 与消息 assistant_name/persona_id，支持独立多人格、历史身份快照及一次性首轮总结标题；旧身份从运行快照回填，旧标题保留。此前版本 9 新增消息 started_at/finished_at/sent_at 与可空 duration_ms，持久化任务起止和已观测耗时，不推算旧记录。此前版本 8 新增独立 cognition_candidates / cognition_candidate_evidence 暂存区及管理视图，旧 pending/rejected 迁入暂存区，正式事实保持稳定；全局提取默认开关通过独立迁移标记一次性升级。此前版本 7 幂等新增 messages.web_sources JSON 列保存独立网站来源；此前版本 6 追加 cognition_facts（以 kind 区分记忆/实体/关系）、cognition_sources/evidence、cognition_jobs/citations，以及 conversations.memory_auto；版本单调升级，保留原有配置和会话。此前版本 5 追加知识库、版本、分段、任务、引用及 FTS 表；此前版本 4 幂等新增 messages.activities JSON 列保存消息内执行记录，保留版本 2 的 conversations.connection_id/model，并幂等新增 task_notifications 表，完成结果与提醒原子保存，run_id 外键级联删除；保留旧数据，不补发历史任务提醒；后续变更继续追加迁移，不能重建覆盖。0.7.0 显示名称为渡鸦，英文 Raven-Watcher，appId=local.raven.watcher、package name=raven-watcher；默认目录 %APPDATA%/Raven-Watcher/Raven-Watcher-electron，业务库 raven-watcher.sqlite3。旧 agent-workbench/Agent Workbench 中的 workbench.sqlite3 只作为一次性迁移来源，新库存在时不回退、不覆盖。通过 SQLite backup 包含 WAL 提交内容，临时目录准备完成再发布，原库和资料保留。模型接入首先覆盖 Chat Completions，Responses 后续作为独立适配器。

## 待确认项
自动更新源、签名证书、其他操作系统安装包。
