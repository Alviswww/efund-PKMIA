# 后端设计与运行（D1-B / 模块 A / 模块 B / 模块 C）

范围：PostgreSQL + pgvector 迁移、PG 入库队列、PDF/DOCX/TXT 库解析、混合检索、FastAPI 显式工具循环与三个真实只读工具。前端实现及验证边界见 [前端规划与实现](frontend-plan.md) 和 [前端验证](verification/d1-frontend.md)。模块 B 提供独立只读 MCP 与组合 Skill，见 [MCP 运行与边界](mcp-skill.md)；模块 C 的 20 条金融质量评测、消融、并发／故障与容器复现见[评测报告](evaluation-report.md)。录屏、PPT 和业务人工复核仍待补。

## 本地运行

容器全栈运行使用 [README 的一条命令部署](../README.md#一条命令本地部署)；以下为本机开发模式。容器入口使用 `db:5432` 并编码数据库密码，文件挂载至 `/data/files`；Web 镜像只含静态产物与 Nginx 配置，`/api/` 去前缀代理且关闭 SSE 缓冲。新增服务不改变已有数据库卷。

前提：Docker/Compose、Python 3.12+、uv，已有可访问的 OpenAI 兼容模型与 Embedding 配置。保留已有 `.env`，按根目录 `.env.example` 补齐数据库密码、两个连接串、1024 维 Embedding 及演示账号密码。初始化管理员与应用角色必须使用不同密码。Python 运行时默认单次输出上限 4096 tokens；TS 基线的 512 配置不控制 Python 运行时。

```sh
uv sync --project services/backend --frozen
# 根目录启动数据库；不清除命名卷。
docker compose up -d db
cd services/backend
.venv/bin/python -m pkmia.probe
.venv/bin/python -m pkmia.migrate
.venv/bin/python -m pkmia.cli seed
.venv/bin/python -m uvicorn pkmia.api:app --host 127.0.0.1 --port 8000
# 另一个终端，同一目录
.venv/bin/python -m pkmia.worker
```

在线接口文档位于 `http://127.0.0.1:8000/docs`。先通过 `/auth/login` 获取 Bearer token，再进行业务调用。两个预置账号各有独立用户 ID；不提供公开注册。已有账号 seed 不重设密码。Token 12 小时有效，数据库仅存 SHA-256。上传原文件存储在 `artifacts/files`（可配置）；数据库卷与文件目录都需要备份。本机已有其他容器占用 5432，因此本次 `.env` 使用 `PKMIA_DB_PORT=55432`，连接串也使用 55432；原有容器和卷未修改。本 compose 使用独立卷 `pkmia_d1b_pgdata`。

数据库迁移用管理员连接串执行；应用和 worker 只用 `pkmia_app`（非超级用户、无 BYPASSRLS）。首版应用 SQL 显式验证所有者／库范围，未启用 RLS，不声称具有数据库级租户隔离。SQL 迁移含校验和和事务锁，已应用后修改维度会拒绝启动迁移；模型或预处理配置变化同样要求显式重建，不能混用向量。容器中已装扩展不等于数据库已启用扩展，扩展在迁移阶段创建。

## 数据与一致性

| 表 | 用途与约束 |
| --- | --- |
| users / auth_tokens | 预置用户、scrypt 密码摘要、过期 Bearer token 摘要 |
| knowledge_bases / folders | 用户所有权、库内自引用目录外键；目录移动串行并检查祖先链 |
| documents | 稳定 ID、当前库与目录、SHA-256、存储键、状态、删除墓碑；未删除记录库内内容哈希唯一 |
| document_versions | 稳定版本、解析器版本、Embedding profile、人工提供的来源元信息、错误码 |
| embedding_profiles | 模型、维度、预处理版本；当前数据库只接受一个 profile |
| source_blocks | 版本内有序的原文、类型及真实位置；版本与序号唯一 |
| chunks | 原文块对应的检索片段、结构化前缀、全文字段与定维向量；版本与序号唯一 |
| ingestion_jobs | 排队／运行／完成／失败／取消、尝试次数、可用时间、租约、领取令牌；每版本至多一个活动任务 |
| sessions / messages | 用户归属、多轮消息顺序及完成／失败状态 |
| agent_runs / run_events | 每会话至多一个活动 run；有序脱敏事件、完成状态和可获得用量 |
| citations | 消息与版本／块定位及名称位置快照；block ID 不设外键，以允许删除正文后保留引用墓碑 |
| audit_events | 操作者、动作、资源与版本、时间和结果；普通数据库审计记录，不具备防篡改保证 |

去重按同用户同库原文件字节 SHA-256；跨目录重复返回已有文件，跨库独立文件／存储／索引。相同名字不同内容允许共存。跨库移动遇同内容冲突返回 `409`，不自动合并。重命名／移动保留文档、版本和块 ID。

上传文件先落受控目录，文档与任务同事务创建；事务失败清理文件。数据库和文件系统不是跨系统事务，进程在落盘后提交前崩溃可能遗留孤儿文件；当前不提供自动孤儿回收。删除先在事务中标记不可见、取消任务、清除片段与解析正文，再幂等删除原文件；重试 DELETE 可继续清理崩溃遗留文件。

Worker 用 `FOR UPDATE SKIP LOCKED` 领取，租约 180 秒，每批 Embedding 前续租。外部调用期间不持有数据库事务。发布前再次锁文档和任务并校验租约、领取令牌、当前版本及未删除状态；过期 worker 不能覆盖新领取者。崩溃任务租约到期后可重领，最多 3 次；明确失败后可手动重试。成功结果在同一事务发布，ready 前不参与检索。worker 每秒轮询，没有 Redis/Celery。

## 解析与检索

支持文本型 PDF、DOCX、UTF-8 TXT。当前上限：20 MiB 文件、PDF 500 页、DOCX 解压内容 50 MiB、解析正文 200 万字符。PDF 空文字页返回 `OCR_REQUIRED`；不把扫描件当成功。PDF 保留页码及字符区间；DOCX 按正文元素顺序保留段落与表格，表格用行／制表符表达；TXT 保留行号。复杂 PDF 表格、图表语义、OCR 与高亮未覆盖。

每个原文块最多 2400 字符，对应一个检索片段。前缀包括文件名、位置和用户提供的基金代码／份额／报告期；未知元数据不推测。检索先约束用户与库，再分别取向量和关键词候选各最多 40 条，以 `1/(60+rank)` RRF 融合，按原文内容哈希去重，返回 topK。全文使用 simple 配置，中文由 trigram 和字面匹配补充；该基线不等于专业中文分词方案。RRF 分数不是概率或置信度。当前为精确向量扫描，尚无 ANN 容量主张。

## HTTP 与工具契约

| API | 行为 |
| --- | --- |
| POST /auth/login | 返回 Bearer token |
| GET /model-capabilities | 当前登录用户可用的模型能力：thinkingToggle（当前型号是否支持内部思考开关） |
| GET /auth/me | 返回当前 token 对应的 `{ id, username }` |
| GET/POST /knowledge-bases | 当前用户库列表／创建 |
| GET/POST /knowledge-bases/{id}/folders | 目录列表／创建 |
| PATCH /folders/{id} | 重命名并设置父目录 |
| GET/POST /knowledge-bases/{id}/documents | 文件列表／multipart 上传（202，去重可返回已有文件） |
| GET/PATCH/DELETE /documents/{id} | 状态／重命名及移动／幂等删除 |
| POST /documents/{id}/retry | 仅失败状态可重试 |
| GET /documents/{id}/blocks | startBlock 从 0 开始，maxBlocks 1～20；返回 nextBlock |
| GET /search | query、重复 knowledgeBaseIds 参数、topK 1～10 |
| GET/POST /sessions | 当前用户会话列表／创建；列表含首条问题摘要 title、最近运行时间 updated_at 和 knowledge_base_ids，最近活动优先，空会话排后 |
| DELETE /sessions/{id} | 删除本人会话及消息、运行、事件、引用快照；保留审计与知识库原文；活动运行返回 409 SESSION_BUSY，超 180 秒的 running 沿用中断恢复口径；不存在或越权返回 404，成功返回 id/status=deleted |
| GET /sessions/{id}/runs | 当前用户会话运行，按 started_at、id 排序；含 id、state、error_code、started_at、finished_at、knowledge_base_ids、message_id |
| GET /sessions/{id}/messages | 当前用户会话消息 |
| POST /sessions/{id}/runs | question、knowledgeBaseIds、可选 thinkingEnabled（严格布尔，默认 false）；SSE 流，同会话并发 409 |
| GET /runs/{id}/events | 当前用户 run 的有序事件 |
| GET /citations/{id} | 历史快照、当前名称、原文块（含 ordinal 便于向后阅读）或 available=false |

模型工具为 `search_chunks(query, knowledgeBaseIds, topK)`、`list_files(knowledgeBaseId)`、`read_document(documentId, startBlock, maxBlocks)`，禁止额外参数。身份来自认证会话构造的 Scope，模型不能提供 user_id。未知资源与无权访问统一 `NOT_FOUND`，工具错误结构为 `{"error":{"code":"..."}}`。读取有字符上限，文件列表追加 metadata、size_bytes、media_type，超过 100 条及工具输出超限明确报错；大规模列表分页留待后续扩展。

Python 主循环最多 6 轮；单 Agent 最多 10 次工具尝试，多 Agent 运行共享最多 16 次，总超时 150 秒，回答及研究生成的输出上限为关闭思考时 4096 tokens、开启时 8192 tokens（思考与正文共用预算）；未知或非法工具也计数。上下文按字符保守限制（历史最多 12 条且 16000 字符，循环上下文最多 64000 字符），尚非精确 tokenizer 预算。流式使用 Chat Completions SSE，所有 HTTP 请求无自动重试。截断／断流、预算耗尽或无效引用标为失败，已收到内容为部分答案。客户端断开通过任务取消传播；崩溃遗留 run 在下次请求中经过 180 秒恢复窗口后标为 INTERRUPTED。

当轮工具证据和重新鉴权的会话历史证据可获得 citationId；答案采用 `[cite:UUID]`。重复块复用 ID；编造、越界或失效的引用使 run 失败。迁移 `003_citation_messages.sql` 将引用主键改为 `(id, message_id)`，允许同一个有效引用分别关联多条回答，不改写历史审计记录。迁移 `002_run_message.sql` 为 agent_runs 增加唯一 message_id 外键，运行结束时与助手消息同事务写入；历史运行按会话内发起顺序匹配用户消息及其紧随的助手消息，崩溃后未生成助手消息的运行保持 null。迁移保留 001 校验和，并可重复执行。

历史回答及当时名称位置保留；删除后正文不可读，来源不可用，重新上传不接续旧引用。对历史回答中已经出现的摘录不做追溯擦除。

事件包括 run_started、turn_started、text_delta、tool_finished、run_finished，以及 plan_updated、tool_started、thinking_delta、subagent_started、subagent_finished，均带 runId 和持久化的递增 sequence。tool_started/finished 用 agentId 关联子代理，subagent_finished 提供 status、error、citations。thinking_delta 只提供明确的应用阶段说明，不输出模型的内部推理。tool_finished 展示查询摘要和引用元数据，仅允许会话所有者读取；不输出密钥、请求头、内部推理、完整工具结果或上游异常。用量缺失时为 null，费用未核验始终 null。事件表包含回答文本，因此与会话同属私有数据。

## 模块 A：Agentic RAG 与按需并行核对

`PKMIA_AGENT_MODE=agentic`（默认）启用规则路由、显式 Plan 和 Verifier；`react` 保留单 Agent 工具循环；`rag` 仅固定调用一次 search_chunks 后生成回答，禁止追加工具。`PKMIA_ENABLE_MULTI_AGENT=true`（默认）仅允许有效规划中 2～3 个独立任务并行，设为 false 时按计划单 Agent 执行。配置在启动时校验，修改后重启 API 生效。

简单单实体事实题直接检索。对比、A/C、多个基金代码或跨库问题触发一次 JSON 规划（20 秒，1200 输出 tokens）；失败降级为 ReAct 并发出阶段提示。`agent_plan.py` 校验规划与核验结构。研究子代理通过 asyncio.gather 在独立上下文内运行，每个最多 3 次只读工具调用、55 秒；共享 Scope、总工具预算和受 asyncio.Lock 保护的证据池。某子代理失败会保留其他结果，并将失败维度交给主控明确说明；取消运行会等待所有子任务取消完成。

当前 GLM-5.1 / GLM-5 / GLM-4.7 / GLM-4.6 默认显式关闭内部思考，防止推理 token 占满 JSON/正文预算。用户可在提问中传 thinkingEnabled=true，为本轮回答、主控工具循环及资料研究子代理启用；选项保存在不可变的运行 Scope 中，不修改共享模型或全局设置，run_started 记录 thinkingEnabled。短 JSON 的 Planner/Verifier 始终关闭思考并保持原有输出预算。开启的回答/研究调用增加等量输出余量供思考使用（合计 8192 tokens），150 秒总时限和工具预算不变。内部推理不进入前端事件或回答。其他型号不发送 GLM 专用参数；开启请求返回 422 THINKING_UNSUPPORTED，且不创建 run 或用户消息。[官方参数依据](https://docs.z.ai/guides/capabilities/thinking)，本模块另以真实服务和 MockTransport 验证。

复杂路径先收集草稿，再核对原文引用、实体/份额、报告期、费率单位及投资者/渠道/持有期条件；Verifier 最多 20 秒、900 输出 tokens。发现缺口或核验不可用时，只允许一次定向 search_chunks，再生成最终回答且不再开放工具。预算耗尽时附上核验限制。对于所引文档原文明示的报告送出日及准则施行日，另外执行确定性时效门禁（支持中文日期）；若准则晚于报告送出，限制为带引用的原文对照并明确暂不能判定历史合规，不根据报告期或文件名推测日期。简单路径直接流式输出；复杂路径的草稿不向客户端输出，核验/补检完成后按接收片段发射最终正文。模型判断仍有误判可能，不能把该门禁当作金融事实正确率保证或取代模块 C 的质量评测。

历史证据只从当前用户、当前会话的已完成助手消息装载，并联表检查当前知识库范围、活跃文档版本和原文块。最多装载 40 个引用，历史证据序列化超过 24000 字符时缩到 8 个；未装载的旧引用不可直接沿用。只把最终正文实际使用的引用关联到新消息。核验只接收草稿引用的原文，另有 48000 字符上限；主循环上下文仍限制 64000 字符。

search_chunks 超过输出预算时按排名减少返回片段数量，保留每个原文块完整，并返回 `truncated=true` 与补读提示；不裁断表格后把残片当完整证据。零命中/错误引导放宽查询、减少 topK 或 list_files/read_document；这些提示不会放宽工具预算或权限。

### 原始三库资料导入（历史基线）

```sh
cd services/backend
.venv/bin/python -m pkmia.seed_dataset --dir /path/to/public/efund-data --username demo
.venv/bin/python -m pkmia.verify_agentic
# 只复测对比，避免重复消耗已通过案例的模型调用
.venv/bin/python -m pkmia.verify_agentic --case comparison --output /path/to/report.json
```

`seed_dataset.py` 仅接受显式白名单中的 12 个文件名，导入前检查全部存在，不扫描或导入 API 说明。使用已有账号，不创建/修改密码；通过 Service 和真实 Worker 建三库及多层目录、上传、解析和 Embedding。重复执行复用库、目录与同哈希文档；并发导入创建阶段用 PG 事务咨询锁串行。失败文档不会被自动重试或伪造为 ready，需走既有重试流程；等待终态上限 600 秒，输出每份 status、块数、向量片段数及 error_code，存在失败或超时则非零退出。

本次数据集中 `广发基金产品.docx` 经用户确认是故意留白的负例，预期为 failed / EMPTY_TEXT / 0 块 / 0 向量，其余 11 份应 ready。因此完整样本集的导入命令预期退出 1；验收需核对该唯一预期失败，不能把任意失败都当作通过。真实结果和首次失败/修复记录见 [模块 A 验证](verification/d2-agentic-rag.md)。

### 双源四库迁移与评测

双源36题、三次重复及消融的正式结果见[双源评测报告](verification/dual-source-evaluation.md)。原20题报告保留为历史基线。

当前 demo 已合并 `efund-data`／`efund-data2` 的显式业务白名单：26 份不同内容文件，25 份 ready 和上述唯一空文件负例。分类为易方达基金资料、同业基金资料、公募基金法规与规则、私募基金法规与规则。两来源共用同一向量 profile，在所选知识库范围内联合检索；用户和选库权限仍在服务端过滤。来源目录不再构成独立检索分区。

`pkmia.dual_dataset` 是本次迁移入口；不要再向当前四库 demo 执行上面的旧三库导入命令，否则会重新建立历史分类。以下命令从 `services/backend` 执行：

```sh
# 只解析显式白名单，校验哈希与预期空文件；不调用模型
.venv/bin/python -m pkmia.dual_dataset --stage inventory --source-root /path/to/datasets
# 已授权迁移：先备份，再清理 demo 会话、迁移分类并导入；可能产生 Embedding 费用
.venv/bin/python -m pkmia.dual_dataset --stage prepare --source-root /path/to/datasets
# 从冻结备份建立独立评测库，保留 demo 展示环境
.venv/bin/python -m pkmia.dual_dataset --stage clone
```

`prepare` 在存在完成回执时拒绝再次清理会话；它是受保护的一次性迁移入口，失败后应先检查备份与检查点。源目录下须分别有两个同名子目录；API 说明文件不在白名单中。本次清理前后备份、导入回执、文本向量缓存位于本地 `artifacts/dual-source-20261210/`，不提交公开仓库。不要在评测冻结后重写 inventory 或覆盖这些证据。

新的 36 题／40 轮定义在 `eval/cases_fund_union_36.json`。`pkmia.dual_eval --stage validate` 仅核验题目与可见原文；`--stage run` 执行已批准的三次重复、共504轮真实矩阵，会消耗额度；`--stage summarize` 只汇总保存结果。网络异常诊断入口为 `PYTHONPATH=. .venv/bin/python eval/run_dual_observed.py --stage run`：在相同矩阵外增加脱敏失败HTTP观察，不修改请求；`--stage probe` 会额外发送一次最多8-token的独立诊断，不属于正式矩阵，不应反复运行。正式修正版独立保存在 `artifacts/dual-source-20261210/formal-v2/`，代码／语料指纹变化或暂停记录会阻止继续调用；不可删除账本后重跑。固定RAG过程提示匹配其禁用工具的能力，过程检查与共同质量检查分别报告。长期记忆在该矩阵内禁用，线上默认行为不因此改变。

## 验证

离线检索脚本 `pkmia.retrieval_ablation` 的重排模型读取 `.env` 中的 `PKMIA_RERANK_MODEL`，命令行 `--rerank-model` 优先覆盖；显式传入 `--with-rerank` 才会调用重排。重排复用 `PKMIA_MODEL_BASE_URL`、`PKMIA_MODEL_API_KEY` 和身份请求头，目标路径为基础地址加 `/rerank`。未配置模型而启用重排时，在解析参数阶段报错，不开始实验；仅填写模型名不会改变 demo 在线问答。模型名称不再隐式使用旧实验的默认值。

```sh
cd services/backend
# 无数据库的解析单测；数据库项明确 skip
.venv/bin/python -m pytest -q
# 迁移本地数据库后，PG 集成测试（自动创建并清理独立临时数据库，需要管理员连接）
PKMIA_TEST_DB=1 .venv/bin/python -m pytest -q
# 真实 HTTP、三格式入库、混合检索、工具循环与多轮（消耗少量模型额度）
.venv/bin/python -m pkmia.live_verify --samples /path/to/public/efund-data
```

真实验证器仅选定基金 PDF、基金费率 DOCX 和公开公告 TXT，不读取目录内 API 使用说明。真实结果与模拟模型工程测试分开记录，证据见 [D1-B 验证](verification/d1-backend.md)。Q-09 独立模型复现边界仍待确定，不据本地启动标记 C-03 全部通过。

迁移重放、数据库容器重启和备份恢复验证命令：`.venv/bin/python -m pkmia.verify_persistence`，可用 `--output-dir` 指定独立证据目录。只在没有活动入库／对话请求时执行；会重启本 compose 的 db 并创建、清理临时恢复库，原文件与数据库备份均保存在忽略的 artifacts 下。当前比较 16 张业务表的行数与内容哈希，而非只比较行数；文件同时核对 ZIP 可恢复性与持久文件哈希。模块 C 的 `compose_verify` 将该检查限定到独立 smoke 项目、数据库端口与文件目录，不重启演示库。
