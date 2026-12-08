# 本地 MCP 与组合 Skill（模块 B）

对应 P1-05、DEL-01。`services/backend/pkmia/mcp_server.py` 使用官方 Python MCP SDK（锁定 1.30.0，1.x API），提供本地 stdio JSON-RPC。与 API/worker 共用数据库、认证、Service 与三工具契约；不经过 Agent runtime，不提供写工具、网络监听或任意 SQL。模块没有修改表结构、模块 A runtime 或前端。

## 启动与宿主配置

```sh
uv sync --project services/backend --frozen
uv --directory services/backend run --frozen python -m pkmia.cli mcp-token --username demo
# 上一步交互输入现有账号密码，stdout 只输出 12 小时 Bearer token。
# 在宿主的私有环境中设置 PKMIA_MCP_TOKEN，不把真实 token 放进命令历史或提交文件。
uv --directory /ABSOLUTE/PATH/PKMIA/services/backend run --frozen python -m pkmia.mcp_server
```

签发使用既有密码登录，不绕过认证、不存明文 token；数据库仍仅存摘要。服务 stdout 专用于协议，日志与固定脱敏启动错误发往 stderr。重定向 token 输出时自行保护文件权限，不把 token 贴到聊天或日志。服务从仓库绝对位置读取本地 `.env`，宿主 env 优先；不依赖宿主 cwd。

宿主配置见 [JSON 示例](../skills/pkmia-knowledge-base/mcp-config.example.json)。替换绝对路径和本地 token。`PKMIA_MCP_KB_IDS` 可选：**删除整个变量**表示当前用户全部库；设置为空、含空项、非法 UUID、他人库或已删除库均 INVALID_SCOPE，整个调用失败，不静默过滤。白名单不能扩大用户权限。环境修改需重启宿主子进程；数据库中的 token 有效性、用户状态和库列表每次调用重查，新增库与删除立即反映在后续调用。执行检索/读取还会复验所有者和当前文档状态；不承诺并发删除能撤回已返回内容。

工具发现公开静态 Schema，不含凭据；每次工具调用要求有效身份。调用身份不来自参数。

| 工具 | 参数与结果 |
| --- | --- |
| list_knowledge_bases | 无参 `{}`；返回 knowledgeBases（id、name） |
| list_files | knowledgeBaseId；返回 files、状态及元信息 |
| search_chunks | query、knowledgeBaseIds、topK；返回原文片段、版本、位置及 RRF 分数 |
| read_document | documentId、startBlock、maxBlocks；返回原文块和 nextBlock |

后三项 Schema 原样来自 `pkmia.tools.SCHEMAS`，执行直接委托 `pkmia.tools.execute`。错误统一为 `isError=true`、结构化 `error.code` 和同内容 JSON 文本，不返回异常详情或非法参数原文。UNAUTHORIZED、INVALID_SCOPE、NOT_FOUND、NOT_READY、INVALID_ARGUMENTS、OUTPUT_LIMIT、EMBEDDING_FAILED、TOOL_FAILED、UNKNOWN_TOOL 的恢复行为见 [工具 Skill](../skills/pkmia-knowledge-base/SKILL.md)。

复用 Service.audit 写入固定 `mcp:工具名:结果码` action，actor 为鉴权用户（无法鉴权时 null），resource/version 为 null。审计不记录文档正文、文件名、查询、用户输入参数、token 或连接串；审计失败时调用返回 TOOL_FAILED。业务工具只读，审计和 token 签发仍会写既有审计／认证表，不是数据库只读角色。普通 PG 审计没有防篡改保证。

## Skill 与外部协同

将两个 Skill 文件夹安装到宿主支持的 Skill 目录（不同宿主的配置格式需自行映射），从 [公募基金核对 Skill](../skills/fund-report-verification/SKILL.md) 调用工具规范。独立客户端验收覆盖文档内四工具名称与真实 Schema，不能等同于所有宿主自动加载 Skill 的行为验收。

配置中的 aktools 与 time 为可选项，不需要时删除对应配置片段；它们在独立环境中运行，不属于 PKMIA 后端或测试依赖。示例依据 [AKShare 官方配置](https://github.com/akfamily/akshare/blob/main/docs/mcp.md) 和 [Time 参考服务](https://github.com/modelcontextprotocol/servers/tree/main/src/time)，首次 uvx 启动可能下载依赖；生产宿主应自行验证并固定外部版本。

组合流程先查内部原文，再按需用 aktools 的 search_interfaces → describe_interface → get_data 核对公开基础信息，用 time 的 get_current_time / convert_time 明确时区。仅发送必要公开标识，不传内部原文或密钥；不调用 AKTools 写文件工具。区分报告期、披露日、准则生效日与查询时点，外部冲突保留各自来源口径，不覆盖内部历史原文。外部不可达时保留内部核对并声明交叉校验缺失，不阻塞内部服务、不无界重试。

## 复现验证

```sh
cd services/backend
PKMIA_TEST_DB=1 .venv/bin/python -m pytest tests/test_mcp.py -q --tb=short
# 已完成公共基金数据导入后；优先使用宿主 PKMIA_MCP_TOKEN。
# 未设置时用本地 API 和已有 .env 演示账号登录，只用于取得 token。
.venv/bin/python -m pkmia.mcp_client_demo
```

客户端独立通过 `mcp.client.stdio` 启动服务、发现工具并调用，读取三库 11 份 ready 原文、对每份执行真实 Embedding 检索，检查故意空 DOCX 及错误语义。报告默认写入忽略的 `artifacts/d2-mcp-live.json`，仅保存文件名、状态、块数、正文摘要哈希、验证项与时间，不存正文、查询或凭据。当前完整数据集之外的库不参与该专用演示。测试使用隔离临时 PG 数据库与确定性本地 Embedding HTTP fixture；真实服务证据另列，见 [验证记录](verification/d2-mcp-skill.md)。
