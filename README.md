# PKMIA

个人知识管理智能助手。项目将知识库管理、文档解析和检索封装为 Agent 可自主调用的工具，提供多轮对话、流式回答、可追溯引用及可查看的调用过程。

当前已实现 FastAPI Python 显式工具循环、PostgreSQL + pgvector、PG 入库队列、Agentic RAG 与 React 前端。D1-A TypeScript 模块保留为协议对照基线。模块 B 的本地只读 stdio MCP 与组合 Skill 已通过独立客户端、动态权限边界及真实 Embedding 验证，见 [MCP 与 Skill](docs/mcp-skill.md) 和 [验证记录](docs/verification/d2-mcp-skill.md)。模块 C 的质量评测、工程负载与部署结果及剩余交付边界见[评测报告](docs/evaluation-report.md)。

## 项目入口

- [需求基线](docs/requirements.md)：功能范围、项目约束和交付清单。
- [验收矩阵](docs/acceptance.md)：验证方法与证据要求。
- [路线图](docs/roadmap.md)：五日里程碑、压缩推进方式和后续版本。
- [技术方案评审](docs/architecture-options.md)：已批准选型的理由、替代方案、代价与待补实测证据，以及金融场景、并发及可靠性验证设计。
- [Agent 运行模块](docs/agent-runtime.md)：代码边界、工具／事件契约、配置、探测步骤及已知限制。
- [D1 首个模块验证](docs/verification/d1-agent-runtime.md)：工程测试证据与尚未验证的事项。

- [D1-B 验证结果](docs/verification/d1-backend.md)：19 项工程测试、三格式真实模型闭环与重启／恢复证据。
- [D1-B 后端设计与运行](docs/backend.md)：Schema、API、队列与删除语义、配置、启动及测试。

- [前端方案与运行](docs/frontend-plan.md)：已确认方案、实现入口及开发命令。
- [前端验证结果](docs/verification/d1-frontend.md)：单测、真实代理联调及浏览器未覆盖边界。

## 一条命令本地部署

先保留已有配置；新环境将 [.env.example](.env.example) 复制为 `.env`，填写模型服务、Embedding 标识／维度、两个随机数据库密码和两个演示账号密码。配置完成且 Docker 可用后：

```sh
docker compose up -d --build
```

Web 默认入口为 `http://127.0.0.1:8080`，API 默认 `127.0.0.1:8000`。API 与 worker 通过服务名 `db:5432` 连接数据库；入口会安全编码密码，本机直跑仍使用 `.env` 中的数据库 URL。若开发 API 已占用 8000，在 `.env` 设置 `PKMIA_API_PORT=18000`。前端仅通过 Nginx `/api/` 同源代理访问服务。

迁移与账号初始化成功后才启动 API／worker，API 健康后启动 Web。数据库复用 `d1b_pgdata` 卷，文件默认绑定 `artifacts/files`，与本机默认存储一致；若本机使用自定义存储目录，设置 `PKMIA_COMPOSE_STORAGE_DIR` 指向同一位置。`docker compose down` 后再次启动保留数据；不要使用 `down -v` 清除数据库卷。新克隆不会附带演示语料，资料导入方式见[后端运行说明](docs/backend.md)。模型或向量维度变更须显式重建索引，不能混用。

本轮使用独立项目、端口和模型替身验证了构建、迁移、Nginx SSE、重启及备份恢复；这不等于已验证公开第三方模型可替换公司专属服务，Q-09 仍保留边界。

## 本机开发与验证

使用 Node.js 24（本机验证版本见 `.node-version`），在仓库根目录执行：

```sh
npm ci --ignore-scripts
npm test
```

测试会编译 TypeScript 并在 `127.0.0.1` 随机端口启动模拟服务，不读取 `.env`、不调用外部模型。`npm run build` 可单独编译。

真实能力探测：首次将 [.env.example](.env.example) 复制为本地 `.env`，填写已有服务配置（保留已有 `.env`，不要覆盖）；然后运行：

```sh
npm run probe:model -- --live
```

该命令使用少量自编资料，最多三次模型轮次及两次 Embedding 请求，不自动重试；会消耗已有 API 额度。脱敏控制台结果指向本地 `artifacts/model-probe.json`，其中模型标识仍属于本地配置资料，整个目录不入库。配置、结果说明见 [模块文档](docs/agent-runtime.md)。

前端（后端 API 与 worker 须按后端说明另行启动）：

```sh
# 先应用后端新增迁移，再启动 API / worker
cd services/backend
.venv/bin/python -m pkmia.migrate
cd ../..
npm run dev:web     # http://127.0.0.1:5173；/api 代理到 127.0.0.1:8000
npm run test:web    # 18 项前端单测
npm run build:web  # TypeScript 类型检查与生产静态构建
```

前端仅保存 Bearer token 到 sessionStorage，不读取根目录 `.env`。生产静态产物在 `services/web/dist`；开发使用 Vite 代理；容器部署使用上述 Nginx 同源反向代理。

D1-B 数据库通过 `docker compose up -d db` 启动；Python 后端迁移、worker 和 API 的命令见 [后端运行说明](docs/backend.md)。完整容器化复现及各层验证的实际结果见[评测报告](docs/evaluation-report.md)，不同验证层不相互替代。

## 模型服务资源

项目已有考核方提供的模型 API 额度，用户已验证凭据可用；后续优先复用现有服务，具体能力及复现边界见 [需求基线](docs/requirements.md#已有模型资源与复现边界)。服务地址、密钥和调用身份通过后端环境配置提供，不写入仓库或前端。仓库仅保留脱敏的配置示例；一条命令启动仍以依赖和必要环境变量配置完成为前提。


## 模块 C 评测与工程验证

在 `services/backend` 目录使用已同步的 Python 环境执行：

```sh
# 只核对 19 条真实业务用例与库内原文，不调用模型
.venv/bin/python -m pkmia.eval_runner --validate-only
# 真实评测：先用一轮预算跑 Q01，再续跑；所有命令共享 35 轮账本
.venv/bin/python -m pkmia.eval_runner --max-runs 1
.venv/bin/python -m pkmia.eval_runner --resume --max-runs 22
# Q20：独立临时库，2 轮对话，另有 1 次样本 Embedding
.venv/bin/python -m pkmia.eval_runner --fixture isolated --case Q20 --max-runs 2 --output ../../artifacts/eval-c-security.json
# 缩减消融：每种模式 4 轮
.venv/bin/python -m pkmia.eval_runner --mode rag --case Q06,Q09,Q12,Q17 --max-runs 4 --output ../../artifacts/eval-c-rag.json
.venv/bin/python -m pkmia.eval_runner --mode react --case Q06,Q09,Q12,Q17 --max-runs 4 --output ../../artifacts/eval-c-react.json
.venv/bin/python -m pkmia.real_probe
# 只重新判读已有回答，不连接数据库、不重问模型
.venv/bin/python -m pkmia.eval_runner --regrade --output ../../artifacts/eval-c-quality.json
# 下两项只调用本机替身；临时库／独立 Compose 项目，不改演示资料
.venv/bin/python -m pkmia.load_verify
.venv/bin/python -m pkmia.compose_verify
```

每轮真实 HTTP 对话在发送前记入本地 `artifacts/eval-c-budget.jsonl`，即使中断也计入；达到 35 轮后拒绝继续。不要删除账本以绕过预算。每个 HTTP 对话仍可能发起多次聊天、规划、核验和 Embedding 请求；35 轮不是 35 次模型请求或固定金额。续跑复用已结束结果（包括失败），不自动重试；选集、模型、语料版本或核心代码变化时须使用新结果文件并重新评审预算。`--max-runs 1` 的首次命令会因后续用例预算不足返回非零，这是有意的单题检查点。

默认 `demo` fixture 只运行 Q01–Q19，Q20 必须使用隔离 fixture；报告应合并两者才能称 20 条完成。输出、回答正文、事件流、计量和详细日志只保留本地，公开报告记录脱敏结论。依赖：本地数据库管理连接可创建／删除临时库，Compose 验证还需要 Docker 和空闲的 55433/18000/18080 端口。

## 交付物索引

| 编号 | 内容与位置 | 状态／边界 |
| --- | --- | --- |
| DEL-01 | 后端 `services/backend`、前端 `services/web`、[MCP/Skill](docs/mcp-skill.md) | 源码与独立 MCP 示例已提供。 |
| DEL-02 | [后端数据模型](docs/backend.md) | 对应已落地迁移。 |
| DEL-03 | [HTTP API](docs/backend.md)、运行中 `/docs`、[MCP 工具](docs/mcp-skill.md) | 实际接口及参数以代码生成的 Schema 为准。 |
| DEL-04 | [后端流程](docs/backend.md)、[架构取舍](docs/architecture-options.md)、[前端方案](docs/frontend-plan.md) | 已实现范围与限制分开说明。 |
| DEL-05 | [评测报告](docs/evaluation-report.md)、`services/backend/eval/cases_fund_20.json` | 首次实测与失败分析，非全面正确性保证。 |
| DEL-06 | [演示脚本](docs/demo-script.md) | 录屏文件待人工制作。 |
| DEL-07 | [答辩大纲](docs/demo-script.md) | PPT 文件待人工制作。 |
| DEL-08 | 本 README、Compose、Dockerfile、`.env.example` | 本地应用／存储复现；专属模型替代实测仍待补。 |
