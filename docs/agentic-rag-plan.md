# PKMIA 模块 A：Agentic RAG、轻量 Multi-Agent 与真实基金数据入库规划

更新日期：2026-12-08。状态：**模块 A 已实施；实际验证与边界见 [验证记录](verification/d2-agentic-rag.md)。**

本方案基于 [需求基线](requirements.md)、[验收矩阵](acceptance.md)、[路线图](roadmap.md) 及已落地的 [D1-B 后端设计](backend.md) 编写，聚焦将现有单层工具循环（`services/backend/pkmia/runtime.py`）升级为面向公募基金核对场景的 **Agentic RAG + 按需轻量 Multi-Agent** 运行时，并完成 12 份真实公开公募基金资料的向量入库验证，同时为后续模块 B（MCP + Skill）与模块 C（20 条对照评测）打好统一内核与消融开关。

---

## 1. 现状诊断与升级目标

当前 `runtime.py` 已具备真实工具调用循环、混合检索与引用持久化，但仍有 4 处核心短板：

1. **跨轮引用契约缺陷**：追问时若模型直接沿用前轮对话历史中的 `[cite:UUID]` 而不重新调工具，因 `evidence` 仅记录当轮工具结果，会触发 `INVALID_CITATION` 失败。
2. **缺少显式规划与自检闭环**：面对多基金、A/C 双份额或跨报告期对比问题，仅靠一句 System Prompt 驱动单层 ReAct，容易漏查文档、混用份额/报告期或跳过表格翻块精读。
3. **缺少多文档上下文隔离**：长篇季报与多份产品资料概要混在同一上下文窗口中容易产生实体混淆（Context Pollution）。
4. **前端进度插槽尚未点亮**：前端 `AgentActivityPanel` 已预留 `plan_updated`、`thinking_delta`、`subagent_started` 等扩展槽位，但后端目前仅发射基础 5 类事件（甚至无 `tool_started`）。

### 本模块交付目标
- **核心能力**：自适应路由（快路径 / 规划路径 / 按需并行多 Agent 路径）、显式查询分解、渐进式检索与失败降级、会话级跨轮证据池、金融数值/引用自检门禁（最多 1 轮受控补检）。
- **可评测设计**：内置可配置运行模式开关（`PKMIA_AGENT_MODE` 与 `PKMIA_ENABLE_MULTI_AGENT`），为模块 C 的 20 条评测集提供「固定 RAG 基线 / 基础 ReAct / Agentic RAG / Multi-Agent」零代码改动消融对照能力。
- **真实数据验证**：提供幂等数据集导入脚本，将 12 份真实公开公募基金资料按 3 个知识库与多层目录导入 `demo` 账号并完成真实向量入库与问答核验。

---

## 2. 总体架构与自适应执行流

```mermaid
flowchart TD
    Q["用户提问 + 授权知识库范围"] --> CTX["加载会话历史与跨轮有效证据池"]
    CTX --> ROUTE["轻量意图路由器"]
    ROUTE -->|"单实体/单事实（快路径）"| FAST["单 Agent 渐进检索与精读"]
    ROUTE -->|"多维度/多文档/对比（规划路径）"| PLAN["生成结构化核对计划 (plan_updated)"]
    PLAN -->|"子任务数 < 2 或关闭多 Agent"| SINGLE["按计划顺序检索与翻块精读"]
    PLAN -->|"子任务数 >= 2 且开启多 Agent"| MA["并行 Document Researcher 子代理 (最多3并发)"]
    MA --> MERGE["主控汇总子代理结构化证据包"]
    FAST --> VERIFY["金融核验门禁与引用校验"]
    SINGLE --> VERIFY
    MERGE --> VERIFY
    VERIFY -->|"证据充分且引用有效"| STREAM["流式生成最终回答 + 持久化"]
    VERIFY -->|"发现实体/份额/证据缺口（限 1 次）"| REFINE["受控补充检索 (Refine)"]
    REFINE --> STREAM
```

### 运行模式开关（供模块 C 消融对照）
在 `services/backend/pkmia/config.py` 新增两个可选环境变量（均提供安全默认值，不破坏既有测试）：

| 环境变量 | 可选值 | 默认值 | 行为说明 |
| --- | --- | --- | --- |
| `PKMIA_AGENT_MODE` | `agentic` / `react` / `rag` | `agentic` | `agentic` 启用自适应路由 + Plan + Verifier；`react` 回退为现有单层 ReAct 循环；`rag` 仅执行一次固定 `search_chunks` 拼上下文（仅作评测基线）。 |
| `PKMIA_ENABLE_MULTI_AGENT` | `true` / `false` | `true` | 控制复杂多实体对比题是否按需派发并行只读子代理。 |

---

## 3. 五大核心机制设计

### 3.1 会话级跨轮证据池（修复 `INVALID_CITATION`）
- **根因**：`Runtime.events()` 中 `evidence` 每次新建为空字典，模型在追问中复用上一轮已验证的 `[cite:UUID]` 时被判定为未知引用。
- **修复方案**：
  - 在 `begin()` / `events()` 初始化阶段，查询该 `session_id` 下历史已完成助手消息关联的 `citations` 记录，联表校验对应 `documents` 满足：`owner_id = scope.user`、`deleted_at IS NULL` 且 `knowledge_base_id = ANY(scope.knowledge_bases)`。
  - 将满足条件的活跃历史引用预装载进当轮 `evidence` 字典（标记 `fromHistory: true`）；若历史引用的文档已被删除或不在当前勾选的知识库范围内，则**不装载**，并在系统上下文中提示模型对已移除文档重新核查或明确说明缺失。
  - 最终落库时，仍只对回答正文实际使用的 `[cite:UUID]` 写入本条消息的 `citations` 记录，保持引用审计链完整。

### 3.2 自适应意图路由与显式规划（Router & Planner）
- **低成本路由原则**：避免简单问题白白多花一次 LLM 调用。
  - 先基于规则 + 轻量判断识别复杂信号（如包含“对比/比较/差异/区别”、同时提及 ≥2 个基金代码/产品名/份额类别 A 与 C、或跨报告期/跨库合规核对）。
  - 简单事实题直接进入 **Fast Path**（不发冗余 `plan_updated`）。
  - 复杂题触发一次**结构化 JSON 规划调用**（严格限制 max_tokens 与超时），输出：
    - `mode`: `"single_plan"` 或 `"multi_agent"`
    - `steps`: 2～5 条简洁中文核对步骤（通过 `plan_updated` 推给前端 `AgentActivityPanel`）
    - `subtasks`:（仅 `multi_agent` 时）2～3 个独立子任务，每个子任务明确 `agentName`（如 `化工联接A核查员`、`化工联接C核查员`）和 `focusQuery`。
  - 若规划解析失败或超时，**自动降级回单 Agent ReAct**，绝不阻塞主流程。

### 3.3 渐进式检索、表格翻块与失败自愈（Progressive Retrieval）
- 保持 `tools.py` 三个核心工具契约稳定（`list_files`、`search_chunks`、`read_document`，未来模块 B 的 MCP Server 直接复用），增强系统策略与运行时引导：
  - **先盘点后精查**：当知识库文件数较少或涉及特定版本/报告期时，引导模型先调 `list_files` 读取文件名与元信息（基金代码、份额、报告期）再定向检索。
  - **表格/长段补读**：当 `search_chunks` 片段末尾出现截断或表格不完整时，引导调用 `read_document(documentId, startBlock, maxBlocks)` 向前后翻块补全。
  - **受控失败降级**：当 `search_chunks` 返回 0 命中或结构化错误时，工具结果附带轻量提示（如建议放宽关键词、改用同义词或先调用 `list_files`），受单轮总工具预算（建议单 Agent 上限 10 次、多 Agent 总上限 16 次）与总超时（150 秒）硬限制，禁止无限重试。

### 3.4 按需并行轻量 Multi-Agent（Orchestrator + Researcher × N + Verifier）
- **设计动机**：解决公募基金多文档对比（如 A/C 份额两份 PDF、两只基金 2026Q1 季报）中单窗口上下文污染导致的“张冠李戴”。
- **隔离与预算控制**：
  - 仅在 `PKMIA_ENABLE_MULTI_AGENT=true` 且 Planner 拆分出 ≥2 个独立子任务时激活，最多并发 **3 个** `Document Researcher` 子代理（使用 `asyncio.gather`）。
  - **独立上下文、共享证据池与权限**：每个子代理只接收自己的子任务描述与只读工具集，在干净上下文中执行最多 **3 轮** 工具调用，返回紧凑的结构化事实摘要与引用编号；所有子代理共用主运行的 `Scope` 鉴权与 `evidence` 证据字典（通过 `asyncio.Lock` 保护），确保 `citationId` 全局唯一、不跨用户/不串库。
  - **单子代理容错**：某个子代理超时或失败时，向前端发送 `subagent_finished(status="failed")`，主控汇总时保留其他子代理结果并如实说明该维度未获取到证据，不导致整次问答崩溃。
  - **汇总阶段**：主控 Agent（Orchestrator）拿到各子代理的紧凑事实包后，流式生成结构化对比表格与结论。

### 3.5 金融核验门禁与受控补检（Verifier Gate & Bounded Refine）
- 在规划路径 / Multi-Agent 路径中，当证据收集完成进入最终回答前（或对草稿执行轻量检查），核查三项：
  1. 计划中的所有子问题/实体是否均有证据覆盖；
  2. 基金代码、份额类别（A/C）、报告期与费率单位（年费率 % / 申购费 %）是否对齐，无跨实体混用；
  3. 关键结论是否绑定了有效 `citationId`。
- 若检测到证据缺口且预算允许，触发 **最多 1 次** 定向补充检索（Refine），随后直接流式输出最终答案（避免把校验延迟无限放大）。

---

## 4. SSE 事件契约扩展与前端 `AgentActivityPanel` 对接

严格遵循现有 `run_events` 单调递增 `sequence` 契约，扩展以下 5 类事件（字段名与 `services/web/src/core.ts`、`Answer.tsx` 已预留槽位完全对齐）：

| 事件 `type` | 核心字段 | 前端 `AgentActivityPanel` 表现 |
| --- | --- | --- |
| `plan_updated` | `steps: string[]` | 渲染顶部「核对计划」步骤列表（已预留槽位）。 |
| `tool_started` | `tool`, `querySummary?`, `agentId?` | 顶部实时状态栏显示“正在调用检索片段/读取原文…”，时间线展示进行中旋转节点（补齐此前无开始事件的短板）。 |
| `thinking_delta` | `text: string` | 若上游模型返回 `reasoning_content` 或阶段推理摘要，流式追加到可折叠「思考过程」区（不伪造内容）。 |
| `subagent_started` | `agentId`, `agentName`, `text?` | 展开区渲染并行子代理状态卡片（如 `化工联接A核查员 · 进行中`）。 |
| `subagent_finished` | `agentId`, `agentName`, `status`, `error?`, `citations?` | 更新对应子代理卡片为「已完成 / 失败」及命中证据条数，支持按 `agentId` 折叠查看其工具步数。 |

> **前端最小联动改动**：`services/web/src/Answer.tsx` 已实现 `plan_updated`、`thinking_delta`、`subagent_started` 的基础展示；本模块仅需同步补充 `tool_started` 状态文案、以及 `subagent_finished` 对子代理卡片完成态的收敛显示，并补齐对应 Vitest 单测。

---

## 5. 真实公开数据集（12 份公募基金资料）三库编排与导入规范

将用户准备的 12 份真实公开公募基金资料（7 份 PDF + 3 份 DOCX + 2 份 TXT）通过可复用脚本注入预置账号 `demo` 的 PostgreSQL + pgvector 向量库，使演示环境与后续 20 条评测集使用完全一致的真实数据。

### 5.1 三知识库与目录编排（账号：`demo`）

| 知识库名称 | 目录 | 纳入文件（白名单，共 12 份） | 建议元信息（按文件填齐） |
| --- | --- | --- | --- |
| **易方达产品资料与公告** | `产品资料概要` | `易方达中证细分化工产业主题...ETF联接发起式A）基金产品资料概要.pdf`<br>`易方达中证细分化工产业主题...ETF联接发起式C）基金产品资料概要.pdf`<br>`易方达中证A500成长交易型开放式指数证券投资基金基金产品资料概要.pdf` | 份额 `A` / `C` / `场内ETF` |
| **易方达产品资料与公告** | `临时公告` | `易方达基金管理有限公司关于旗下部分基金新增流动性服务商的公告.txt` | — |
| **同业基金季报与费率对比** | `2026Q1季报` | `华夏优势增长混合型证券投资基金2026年第一季度报告.pdf`<br>`华夏平稳增长混合型证券投资基金2026年第一季度报告.pdf` | 报告期 `2026Q1` |
| **同业基金季报与费率对比** | `产品与费率` | `贝莱德基金管理有限公司基金费率一览.docx`<br>`广发基金产品.docx` | — |
| **同业基金季报与费率对比** | `风险与上市公告` | `景顺长城全球半导体芯片产业股票型证券投资基金（QDIILOF）二级市场交易价格溢价风险提示公告.pdf`<br>`景顺长城国证粮食产业交易型开放式指数证券投资基金基金资产净值连续低于5000万元的提示性公告.txt`<br>`鹏华中证家电龙头交易型开放式指数证券投资基金上市交易提示性公告.docx` | — |
| **监管准则与合规依据** | `信息披露准则` | `公开募集证券投资基金信息披露内容与格式准则.pdf` | — |

> 2026-12-08 用户补充：`广发基金产品.docx` 是故意留白的空文档负例。实际验收口径为 11 份真实向量入库、1 份明确拒绝（EMPTY_TEXT、零块零向量），不把空文件伪装成入库成功。

### 5.2 幂等导入脚本规格
- 新增 CLI 入口（如 `services/backend/pkmia/seed_dataset.py`，通过 `.venv/bin/python -m pkmia.seed_dataset --dir <数据集路径> --username demo` 运行）：
  - **路径参数化**：严禁在代码中硬编码本机绝对路径，数据集路径通过 `--dir` 参数传入。
  - **显式白名单**：严格只导入上述 12 份公开公募基金文件（默认跳过未列在白名单中的其他文件，确保演示库主题纯粹且安全）。
  - **走真实后端链路**：调用 API（或复用 `Service` + `worker`）完成建库、建目录、上传与异步解析入库；重复执行时复用已存在的库、目录及同哈希文档（幂等不重复入库）。
  - **入库体检报告**：脚本等待全部文件进入终态后，输出每份文件的 `status`、解析块数、`error_code`（如有扫描件或解析异常立即暴露并记录，不掩盖）。

---

## 6. 分步实施清单与验证标准（供 Codex Sol 连续执行）

1. **步骤 1（跨轮证据池与 SSE 扩展事件）**：
   - 修复 `runtime.py` 跨轮引用 `INVALID_CITATION` 问题；补齐 `tool_started`、`plan_updated`、`thinking_delta`、`subagent_started`、`subagent_finished` 事件发射与落库。
   - 新增 `PKMIA_AGENT_MODE` 与 `PKMIA_ENABLE_MULTI_AGENT` 配置开关。
2. **步骤 2（自适应路由、显式 Planner 与 Verifier 自检补检）**：
   - 在 `services/backend/pkmia/` 拆分清晰子模块（如 `agent_plan.py` / `subagent.py` 或在 `runtime.py` 内保持低耦合），实现快路径/规划路径路由、结构化核对计划与最多 1 轮受控 Refine。
3. **步骤 3（按需并行轻量 Multi-Agent）**：
   - 实现 Orchestrator + 并行只读 Document Researcher（最多 3 并发，共享 `Scope` 与锁保护 `evidence` 池，单子代理失败降级）+ 汇总对比。
4. **步骤 4（前端最小联动与单测补全）**：
   - 更新 `services/web/src/Answer.tsx` 与 `Answer.test.tsx`，支持 `tool_started` 实时状态与 `subagent_finished` 完成态收敛；补齐后端 PG 集成测试（确定性模型替身覆盖：跨轮复用引用、Plan 路径、并行 Multi-Agent 汇总与单子代理失败降级、Verifier 补检、模式开关）。
5. **步骤 5（12 份真实基金数据入库与真实端到端核验）**：
   - 实现并运行 `seed_dataset` 将 `/Users/alvis/workspace/datasets/efund-data` 中的 12 份公开资料导入 `demo` 账号三知识库，确认全部解析状态与块数。
   - 使用真实模型运行 3 类代表性验证查询并记录结果（写入 `docs/verification/d2-agentic-rag.md`）：
     1. **单事实快路径**：查询易方达化工 ETF 联接 A 管理费/托管费；
     2. **复杂多文档对比（触发 Plan + 并行 Multi-Agent）**：对比易方达化工 ETF 联接 A 与 C 的费率结构与申购赎回规则，或对比华夏优势增长与华夏平稳增长 2026Q1 季报；
     3. **跨轮追问 + 跨库合规核对**：延续上文追问验证跨轮引用不再报错，并勾选“同业季报库 + 监管准则库”做跨库核对。

### 模块完成与交付标准
- 后端全量 PG pytest 全部通过（含原有 20 项 + 新增 Agentic RAG / Multi-Agent / 跨轮证据测试）。
- 前端 `npm run test:web` 与 `npm run build:web` 全部通过，浏览器实测可见实时计划步骤、工具开始/完成与并行子代理进度卡片。
- 12 份真实公募基金样本导入 `demo` 账号（按用户补充：11 份 ready，故意空文档为 EMPTY_TEXT、零块零向量；其他解析失败或表格切块问题如实记录），3 类真实问答闭环通过。
- 通过全部检查后，同步更新 `docs/verification/d2-agentic-rag.md`、`docs/backend.md` 及本地状态快照，按 [模块交付流程](roadmap.md#模块交付流程) 集中提交并推送。
