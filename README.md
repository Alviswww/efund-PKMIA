# PKMIA

个人知识管理智能助手。项目将知识库管理、文档解析和检索封装为 Agent 可自主调用的工具，提供多轮对话、流式回答、可追溯引用及可查看的调用过程。

当前推进 D1-B：新增 FastAPI Python 显式工具循环、PostgreSQL + pgvector、PG 入库队列及三个真实工具；实现和验证状态见后端文档与验证记录。D1-A TypeScript 模块保留为协议对照基线。前端、独立 MCP 和完整 Demo 尚未完成。

## 项目入口

- [需求基线](docs/requirements.md)：功能范围、项目约束和交付清单。
- [验收矩阵](docs/acceptance.md)：验证方法与证据要求。
- [路线图](docs/roadmap.md)：五日里程碑、压缩推进方式和后续版本。
- [技术方案评审](docs/architecture-options.md)：已批准选型的理由、替代方案、代价与待补实测证据，以及金融场景、并发及可靠性验证设计。
- [Agent 运行模块](docs/agent-runtime.md)：代码边界、工具／事件契约、配置、探测步骤及已知限制。
- [D1 首个模块验证](docs/verification/d1-agent-runtime.md)：工程测试证据与尚未验证的事项。

- [D1-B 验证结果](docs/verification/d1-backend.md)：19 项工程测试、三格式真实模型闭环与重启／恢复证据。
- [D1-B 后端设计与运行](docs/backend.md)：Schema、API、队列与删除语义、配置、启动及测试。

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

D1-B 数据库通过 `docker compose up -d db` 启动；Python 后端迁移、worker 和 API 的命令见 [后端运行说明](docs/backend.md)。完整应用的一条命令启动尚未验收，以上不替代前端、MCP、业务评测和完整交付验收。

## 模型服务资源

项目已有考核方提供的模型 API 额度，用户已验证凭据可用；后续优先复用现有服务，具体能力及复现边界见 [需求基线](docs/requirements.md#已有模型资源与复现边界)。服务地址、密钥和调用身份通过后端环境配置提供，不写入仓库或前端。仓库仅保留脱敏的配置示例；一条命令启动仍以依赖和必要环境变量配置完成为前提。
