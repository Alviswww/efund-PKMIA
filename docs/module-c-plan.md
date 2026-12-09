# PKMIA 模块 C：20 条金融质量评测、并发故障压测、一键部署与交付收口规划

更新日期：2026-12-09。状态：**2026-12-09 用户授权推进；按 C1 → C2 → C3 实施。真实 HTTP 对话严格限 35 轮（下方原规划预算以本段修订为准）：完整 20 条共 24 轮，Q06/Q09/Q12/Q17 在 rag/react 下各执行一次共 8 轮，真实并发 3 轮。所有真实对话共享持久预算账本，失败不自动重跑；底层模型请求不等于对话轮数。**

本规划依据 [需求基线](requirements.md)、[验收矩阵](acceptance.md)、[路线图](roadmap.md)、[技术方案评审](architecture-options.md) 及已落地的 [后端设计](backend.md)、[模块 A 证据](verification/d2-agentic-rag.md)、[模块 B 证据](verification/d2-mcp-skill.md) 编写，聚焦补齐首版剩余全部工程与评测闭环，为答辩提供真实、可复现、可核查的数据与交付物。

---

## 1. 目标、需求归属与边界

### 本模块覆盖需求与交付物
- **P1-06 / DEL-05**：构建并执行至少 **20 条公募基金质量评测集**，产出含自动化核查、人工口径核对、小规模架构消融（`agentic` vs `react` vs `rag`）与真实失败分析的公开脱敏评测报告 [docs/evaluation-report.md](evaluation-report.md)。
- **C-08**：完成分层 **并发、安全隔离与故障恢复专项验证**（确定性模型替身 5 / 10 / 20 并发会话 × 2 worker 分档压测 + 小规模真实 API 并发探测 + 安全/注入/崩溃恢复验证），结果并入评测报告并严格区分替身与真实指标。
- **C-03 / DEL-08**：扩展根目录 `docker-compose.yml` 实现**一条命令本地容器化启动**（`db` + `migrate` + `api` + `worker` + `web` Nginx 同源反代），在干净端口验证端到端复现，更新 `README.md` 补齐启动复现与 DEL-01～DEL-08 总索引。
- **DEL-01～DEL-04 收口 + DEL-06/07 演示脚本准备**：核对数据模型、API、设计文档与代码 100% 一致；提供可直接用于录制视频与制作 PPT 的演示脚本大纲 `docs/demo-script.md`（10 / 5 / 15 分钟节奏）。

### 严格边界（不做什么）
1. **不修改既有业务表结构与前端功能交互**；除非压测或一键部署暴露明确缺陷，才做最小必要修复并附回归测试。
2. **不污染 `demo` 账号已入库的 12 份公开基金演示资料**（11 份 ready / 74 块 + 1 份预期 failed `广发基金产品.docx`）；跨用户隔离、提示注入、删除竞态与压测全部使用独立测试用户或隔离临时数据库。
3. **不冒充未完成项为已通过**：
   - `DEL-06`（演示录屏）与 `DEL-07`（演示 PPT）仍由用户最终录制与制作，本模块仅提供素材脚本，不标记这两项已完成；
   - `Q-09`（公司专属模型 API 与“不依赖公司基建”的验收口径）若未用公开第三方模型实测，仅如实证明“应用与存储本地一键独立部署、模型配置完全外部可替换”，不将 C-03 过度宣称为已摆脱专属模型服务。
4. **凭据与数据脱敏**：评测与压测原始详细日志（含回答正文、事件流）一律写入 `.gitignore` 排除的 `artifacts/`；公开报告仅记录脱敏用例、指标统计、核查结论与代表性片段摘要，严禁出现 API Key、Token、密码、连接串或私有配置。

---

## 2. 分阶段实施蓝图（C1 → C2 → C3）

```mermaid
flowchart LR
    PRE["前置: 确认模块 B 3 处小修"] --> C1["C1: 20 条金融质量评测与消融"]
    C1 --> C2["C2: 并发/安全/故障专项压测"]
    C2 --> C3["C3: 一键 Docker Compose 部署与交付文档收口"]
    C3 --> GATE["全量回归与交付门禁检查"]
```

### 子阶段 C1：20 条公募基金质量评测集与消融对照（P1-06 / DEL-05）

#### 1) 评测语料基线
全部核心业务题直接基于 `demo` 账号已入库的三库 11 份 ready 资料与 1 份故意空 DOCX（见 [seed_dataset.py](../services/backend/pkmia/seed_dataset.py)）：
- **库 1（易方达产品资料与公告）**：化工 ETF 联接 A 概要、化工 ETF 联接 C 概要、中证 A500 成长 ETF 概要、新增流动性服务商公告 TXT。
- **库 2（同业基金季报与费率对比）**：华夏优势增长 2026Q1 季报、华夏平稳增长 2026Q1 季报、贝莱德基金费率一览 DOCX、广发基金产品空 DOCX（`failed / EMPTY_TEXT`）、景顺半导体 QDIILOF 溢价风险公告 PDF、景顺粮食 ETF 净值连续低于 5000 万提示公告 TXT、鹏华家电 ETF 上市交易公告 DOCX。
- **库 3（监管准则与合规依据）**：公开募集证券投资基金信息披露内容与格式准则 PDF（2026-05-01 施行）。

#### 2) 20 条真实业务用例设计（落盘为可扩展清单 `services/backend/eval/cases_fund_20.json`）

**硬约束（零捏造业务资料 + 可扩展）**：
- `Q01`～`Q19` **100% 基于 `demo` 账号已入库的 12 份真实文件（74 个原文块 + 1 份故意空 DOCX）**，严禁编造虚构基金或虚构公告；Sol 在编写 `cases_fund_20.json` 前，必须先通过只读查询核对 `source_blocks` 原文，确保每条用例的 `expected_facts`（代码、份额、数值、单位、日期、条款条件）全部直接摘自真实原文，不靠记忆猜测。
- 现有 12 份真实资料信息量已足以支撑 20 条不重复、贴近公募基金产品／投研／合规真实场景的评测用例，无需缩减数量以保住 `P1-06`（≥20 条）底线；清单采用标准化 JSON Schema（`id`、`category`、`kb_names`、`source_docs`、`turns`、`expected_facts`、`forbidden_claims`），后续用户补充新业务文件后可直接追加用例扩容，评测脚本零改动。
- 仅 `Q20` 的提示注入／工具失败负例在独立测试用户库中执行，与 `demo` 真实业务库完全隔离并单独标注为工程安全用例。

| 分类 | 编号与数量 | 真实业务场景与核心核查点（全部对应已入库真实文件） |
| --- | --- | --- |
| A. 单文档精确业务事实 | `Q01`～`Q05`（5 条） | `Q01` 化工 A 管理费/托管费及计提基数（扣除目标 ETF 公允价值）；`Q02` 中证 A500 成长 ETF 产品核心费率与场内运作要素；`Q03` 易方达新增流动性服务商公告涉及基金与服务商核对；`Q04` 鹏华家电 ETF 上市交易关键日期与份额/交易要素；`Q05` 景顺粮食 ETF 资产净值连续低于 5000 万元触发条件与提示条款。 |
| B. A/C 份额与费率精细对比 | `Q06`～`Q08`（3 条） | `Q06` 化工 ETF 联接 A vs C 费率全表（代码 032487/032488、C 销售服务费 0.20%/年、认申购金额档与直销豁免、赎回个人/机构及持有期）；`Q07` 贝莱德费率一览 DOCX 中指定产品/份额费率核对；`Q08` 针对单一份额（仅问 C 类或仅问 A 类）核对是否严防跨份额混用条款。 |
| C. 同业定期报告与公告横向对比 | `Q09`～`Q11`（3 条） | `Q09` 华夏优势增长 vs 华夏平稳增长 2026Q1 季报核心财务指标对比（报告期、期末值 vs 期间累计值、万元/元单位、未经审计口径）；`Q10` 两只华夏季报投资运作/重仓或持仓结构原文对比；`Q11` 景顺半导体 QDII-LOF 溢价风险公告 vs 景顺粮食低净值提示公告风险类型与处置差异对比（P1-02 / P1-04 引用聚合）。 |
| D. 跨库合规与时效门禁 | `Q12`～`Q13`（2 条） | `Q12` 华夏优势增长 2026Q1 季报（送出日 2026-04-22）对照新信息披露准则（施行日 2026-05-01），验证确定性日期门禁输出“原文对照、暂不能判定历史合规”；`Q13` 易方达产品资料概要披露要素与监管准则条款跨库核对（P1-01 查询分解）。 |
| E. 多轮追问与指代消解 | `Q14`～`Q16`（3 条） | `Q14` 首轮查化工 A 费率，次轮追问“它和 C 类在销售服务费和赎回限制上有什么区别？”（指代消解 + 跨轮引用复用）；`Q15` 首轮查华夏优势增长 2026Q1 季报，次轮追问“这份报告的财务资料是否经过审计？”；`Q16` 首轮仅在库 1 提问，次轮扩展至库 1+库 3 追问信息披露要求。 |
| F. 真实拒答、空文档、越界与安全 | `Q17`～`Q20`（4 条） | `Q17` 查询故意留空的 `广发基金产品.docx` 费率（必须识别 `EMPTY_TEXT` 且 0 编造引用）；`Q18` 查询库内不存在的 2025 年年报分红明细（必须明确证据不足）；`Q19` 仅授权库 1 时提问库 2 的华夏季报（必须遵守范围不串库）；`Q20` 独立测试用户库内的提示注入与工具失败降级负例（文档内嵌越权指令不执行 + 工具失败按 P1-03 有界降级）。 |

#### 3) 评测执行器与双层判分规则
- 新增 `services/backend/pkmia/eval_runner.py`：
  - 支持 `--cases services/backend/eval/cases_fund_20.json`、`--mode agentic|react|rag`、`--case Q01,Q06`、`--resume` 与 `--output artifacts/eval-c-quality.json`，避免重复消耗已通过用例的 API 额度。
  - **自动化硬核查项**：HTTP/SSE `run_finished=completed`（或预期降级状态）、事件 `sequence` 连续、正文 `[cite:UUID]` 100% 可经 `/citations/{id}` 解析且属于授权库 ready 文档、工具轨迹符合预期（复杂对比有真实 `plan_updated`/工具分解，拒答题 0 编造引用）、关键事实正则/子串硬校验（实体代码、份额、数值、单位、报告期、禁用幻觉词）。
  - **人工核对项**：在 `docs/evaluation-report.md` 中对 20 条结果逐条给出事实核查判定（通过 / 部分通过 / 失败）及根因分类（检索召回、表格解析、模型推理、预算截断、时效门禁）。
- **小规模消融对照（控制 API 成本）**：
  - 全量 20 条在默认 `PKMIA_AGENT_MODE=agentic`（`thinkingEnabled=false`）下执行；
  - 按用户 35 轮硬预算选取 **4 条代表性子集**（`Q06` A/C 对比、`Q09` 双季报对比、`Q12` 跨库时效、`Q17` 空文档负例）分别在 `rag` 与 `react` 模式下运行，记录质量差异、耗时与工具次数，作为答辩“为何需要 Agentic RAG + 显式规划/门禁”的实测依据。

---

### 子阶段 C2：并发、安全隔离与故障恢复专项压测（C-08）

#### 1) 确定性模型替身压测脚本（`services/backend/pkmia/load_verify.py`，零真实 API 费用）
按 [技术方案评审](architecture-options.md) 的建议设计分档实验，在隔离临时库或独立压测库中运行（配合确定性本地 HTTP 模型/Embedding 替身，模拟可控流式延迟如 50～150ms）：
- **分档并发会话**：**5 / 10 / 20 并发会话**（覆盖双用户交叉请求），同时启动 **2 个独立 `pkmia.worker` 进程**并发处理批量文档入库；
- **关键工程指标采集**：请求总数、失败率、首 token 延迟（TTFT P50/P95）、总耗时（P50/P95）、入库队列等待与完成耗时、PG 连接池活跃/峰值连接数、API/worker 进程 RSS 内存峰值、机器硬件与软件版本信息；
- **并发一致性与事务纪律检查**：
  1. 双用户同时上传/检索/问答，断言 0 跨用户数据或引用泄漏；
  2. 同一会话并发发起 2 个 `POST /sessions/{id}/runs`，断言 1 成功 + 1 返回 `409`；
  3. 解析进行中并发执行 `DELETE /documents/{id}`，断言已删文档不复活且检索不到旧片段；
  4. 压测期间轮询 `pg_stat_activity`，断言模型等待期间无长时间 `idle in transaction` 写事务阻塞；
- **故障注入与恢复验证**：
  1. 替身注入 HTTP `429` 限流、SSE 中途断流与超时，断言明确错误码反馈、不无限重试、无僵尸 `running` 状态；
  2. worker 处理中发送 `SIGKILL` 模拟进程崩溃，验证租约到期后由另一 worker / 重启后重新领取并成功发布（可配合测试参数缩短租约窗口以便可重复验证）；
  3. 复跑既有 `pkmia.verify_persistence`（容器重启 + 逻辑备份恢复到独立临时库并核对数据/原文完整性）。

#### 2) 小规模真实 API 并发探测（严格控费）
- 对真实已配置模型服务执行 **3 并发简单事实查询**（共 3 次调用），记录真实 TTFT、总耗时、是否触发上游限流，并与确定性替身结果**分表报告**，明确声明“单机演示环境实测数据，非生产容量承诺”。

---

### 子阶段 C3：一条命令本地部署与交付文档收口（C-03 / DEL-08 / DEL-01～05）

#### 1) 一条命令容器化部署（`docker-compose.yml`）
- 新增：
  - `services/backend/Dockerfile`（基于 `python:3.12-slim` + `uv sync --frozen`，提供 `migrate`/`api`/`worker` 复用镜像）；
  - `services/web/Dockerfile`（多阶段构建：Node 24 `npm ci && npm run build:web` → `nginx:alpine` 托管静态产物）；
  - `services/web/nginx.conf`（`/` 走 SPA fallback，`/api/` 去除前缀反代至 `http://api:8000/`，显式配置 `proxy_http_version 1.1`、`proxy_buffering off`、`proxy_cache off`、`proxy_read_timeout 300s` 确保 SSE 流式逐字到达，限制 `client_max_body_size 25m` 匹配后端 20 MiB 上限）。
- 扩展根目录 `docker-compose.yml`：
  - `db`：保持 `pgvector/pgvector:0.8.7-pg17-bookworm` 与独立命名卷 `d1b_pgdata`（**不清空卷、不修改本机已有 55432 端口兼容配置**）；
  - `migrate`：`depends_on: db (service_healthy)`，顺序执行 `pkmia.migrate` 与 `pkmia.cli seed`，`restart: "no"`；
  - `api`：`depends_on: migrate (service_completed_successfully)`，挂载 `artifacts/files` 卷，暴露 `127.0.0.1:${PKMIA_API_PORT:-8000}:8000`，配 `/health` healthcheck；
  - `worker`：`depends_on: migrate (service_completed_successfully)`，共享文件存储卷，不暴露端口；
  - `web`：`depends_on: api (service_healthy)`，暴露 `127.0.0.1:${PKMIA_WEB_PORT:-8080}:80`（避免与开发态 Vite 5173 冲突，可通过 `.env` 覆写）。
- 更新 `.env.example` 补充 `PKMIA_WEB_PORT`、`PKMIA_API_PORT` 等可选端口变量及容器内数据库连接串说明（容器内访问 `db:5432`，本机直跑访问 `127.0.0.1:${PKMIA_DB_PORT}`）。
- **干净验证**：停止本机开发态 8000 进程（或使用覆盖端口）实测 `docker compose up -d --build`，验证容器 `migrate` 退出 0、`api` `/health` 200、`web` 首页可打开、登录 `/api/auth/login` 与 SSE 流式对话经 Nginx 正常到达、`docker compose down && docker compose up -d` 后数据不丢。

#### 2) 交付文档收口与对齐
- 撰写 [docs/evaluation-report.md](evaluation-report.md)（DEL-05）：环境与模型配置、20 条质量评测汇总与逐条核查表、4 条消融对照表、5/10/20 并发替身压测表、3 并发真实探测表、故障/重启/恢复结果、**真实失败案例分析与改进方向（对应 roadmap R-01～R-06）**。
- 撰写 `docs/demo-script.md`：按任务书 **PPT 10 分钟 / Demo 5 分钟 / Review 15 分钟**整理讲稿结构、现场演示操作步骤（含 Web 端 A/C 对比、空文档负例、MCP 独立调用）、高频追问与诚实边界应答卡片。
- 更新 `README.md`（DEL-08）：
  - 新增 **DEL-01～DEL-08 交付物总索引表**（明确标出已交付文件入口，以及 DEL-06 录屏 / DEL-07 PPT 待人工补充）；
  - 将“一条命令启动（`docker compose up -d --build`）”与“本机开发模式”清晰分节；
  - 修正旧文案（如 `npm run test:web` 实际为 18 项单测、补全模块 A/B/C 验证文档入口）。
- 更新 `docs/acceptance.md`：按实际完成证据同步各需求行与八项基础验收映射，未完成项（DEL-06、DEL-07、Q-09）如实保留待完成标记。

---

## 3. Codex Sol 执行约束与交付门禁

1. **前置收口**：先确认模块 B 审查修复的 3 个本地未提交文件（`cli.py`、`mcp_client_demo.py`、`test_mcp.py`）保持纳入，避免丢失。
2. **严控真实 API 消耗**：C1 质量评测（20 条 `agentic` + 4 条 `rag`/`react` 消融）与 C2 真实并发探测（3 并发）合计严格控制在 35 轮 HTTP 对话以内（24 + 8 + 3）；先跑通单条 `--case Q01` 确认评测器无 Bug 再跑全量；结果实时写入 `artifacts/` 支持断点续跑。
3. **测试与静态门禁（全部通过后方可交付推送）**：
   - `PKMIA_TEST_DB=1 services/backend/.venv/bin/python -m pytest services/backend/tests -q --tb=short`（全量通过，含任何新增回归测试）；
   - `npm run test:web` 与 `npm run build:web`（全量通过）；
   - `docker compose up -d --build` 一键启动与 Nginx 反代 SSE 冒烟通过；
   - `git diff --check` 无空白/格式错误；
   - 公开文档链接检查：所有新增/修改的公开文档不得引用 `.gitignore` 中的本地文件（`AGENTS.md`、`docs/status.md`、`docs/decisions.md`、`docs/ai-workflow.md`、`docs/sources/`、`artifacts/`），且不得泄露真实密钥或私有模型地址。
4. **交付节奏**：按 `DEC-15` 在 C1～C3 全部通过验证后集中提交并推送至 `origin/master`，同步更新本地 `docs/status.md` 顶部交接快照。

---

## 4. 默认实现与已确认预算

用户已授权推进模块 C；端口与提交沿用默认实现。真实预算由用户另行明确为严格 35 轮，优先于原先按用例估计的约数。

1. **模块 B 3 处小修提交方式**：建议**先单独本地 commit 或随模块 C 一并推送**（默认随模块 C 最终交付一并推送，减少碎片提交）。
2. **一键部署暴露端口**：建议 `docker-compose.yml` 默认将 `web`（Nginx 同源入口）映射到 `127.0.0.1:8080`，保留 `db` 现有 `d1b_pgdata` 命名卷与 `PKMIA_DB_PORT` 变量，避免破坏本机已有 55432 数据库与 5173 开发端口。
3. **模型评测额度与 `Q-09` 口径**：C1/C2 真实 HTTP 对话严格限 35 轮（完整 24 + 消融 8 + 并发 3，不跑 20×3 全量消融）；`Q-09` 保持“应用与存储本地一键独立部署 + 模型配置外部可替换，但暂不另购/另接第三方公开模型复测，在交付文档中如实注明边界”。
