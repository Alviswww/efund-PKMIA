# PKMIA

个人知识管理智能助手。项目将知识库管理、文档解析和检索封装为 Agent 可自主调用的工具，提供多轮对话、流式回答、可追溯引用及可查看的调用过程。

当前已实现 FastAPI Python 显式工具循环、PostgreSQL + pgvector、PG 入库队列、Agentic RAG 与 React 前端。D1-A TypeScript 模块保留为协议对照基线。模块 B 的本地只读 stdio MCP 与组合 Skill 已通过独立客户端、动态权限边界及真实 Embedding 验证，见 [MCP 与 Skill](docs/mcp-skill.md) 和 [验证记录](docs/verification/d2-mcp-skill.md)。完整 Demo、金融质量评测及完整交付仍待完成。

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

## 启动与验证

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
npm run test:web    # 8 项核心单测
npm run build:web  # TypeScript 类型检查与生产静态构建
```

前端仅保存 Bearer token 到 sessionStorage，不读取根目录 `.env`。生产静态产物在 `services/web/dist`；Vite 开发代理不属于生产部署，生产同源反向代理与完整一条命令部署仍待后续模块。

D1-B 数据库通过 `docker compose up -d db` 启动；Python 后端迁移、worker 和 API 的命令见 [后端运行说明](docs/backend.md)。完整应用的一条命令启动尚未验收，以上不替代前端、MCP、业务评测和完整交付验收。

## 模型服务资源

项目已有考核方提供的模型 API 额度，用户已验证凭据可用；后续优先复用现有服务，具体能力及复现边界见 [需求基线](docs/requirements.md#已有模型资源与复现边界)。服务地址、密钥和调用身份通过后端环境配置提供，不写入仓库或前端。仓库仅保留脱敏的配置示例；一条命令启动仍以依赖和必要环境变量配置完成为前提。
