# 模块 B：本地 stdio MCP 与组合 Skill 验证

日期：2026-12-08。范围为 P1-05 与 DEL-01 的 MCP/Skill 部分；实现、启动及交付文件见 [MCP 说明](../mcp-skill.md)。模块 A runtime、数据库迁移与前端代码未修改。

## 可重复工程验证

```sh
PKMIA_TEST_DB=1 services/backend/.venv/bin/python -m pytest services/backend/tests -q --tb=short
npm run test:web
npm run build:web
git diff --check
```

结果：后端 **52 passed**；前端 **18 passed**；TypeScript/Vite 生产构建通过；差异检查通过。后端保留既有 Starlette TestClient 的 httpx 弃用警告，不影响断言结果。

新增 `services/backend/tests/test_mcp.py`：3 项测试以真实 SDK `mcp.client.stdio` 拉起 Python 子进程（token CLI 用独立 subprocess）。PG 由既有 fixture 创建并迁移独立临时数据库、最后清理；不连接演示业务库。Embedding 由本机 HTTP fixture 提供固定 1024 维向量，属于协议和工程测试，不冒充真实模型服务。

覆盖证据：

- 四工具发现、只读 annotations、后三工具与共享 Pydantic Schema 完全相等、无参发现拒绝额外字段、两个 Skill 的四工具名称一致。
- list_knowledge_bases → list_files → search_chunks → read_document 完整链路。
- 他人库列表、检索、文档读取均 NOT_FOUND；库白名单收窄后三项都拒绝范围外资源。
- 空白名单、非法 UUID、空项、混合本人／他人库、不存在及运行中已删除白名单库全部 INVALID_SCOPE，整个调用失败。
- 同一 MCP 会话内新建／删除库立即反映；删除文档后读取 NOT_FOUND、检索无旧片段。
- 未就绪文档 NOT_READY；非法 UUID、布尔 topK、越界读取、额外 token/user_id 字段 INVALID_ARGUMENTS。
- 缺失／无效 token 以及会话中实时过期 token UNAUTHORIZED。
- 所有负例断言 MCP `isError=true`，JSON 文本和 structuredContent 一致，错误仅含固定码。
- 脱敏审计有 mcp:search_chunks:ok，不含查询或额外敏感参数；CLI 使用密码签发 token、stdout 单行、stderr 无 token/密码，错误密码 stdout 为空。

## 已入库真实资料的独立客户端验证

```sh
cd services/backend
.venv/bin/python -m pkmia.mcp_client_demo
```

2026-12-08 北京时间 17:24 起实际执行并返回 `status=passed`。报告保存在本机忽略的 `artifacts/d2-mcp-live.json`（不推送）；报告仅含文件名、状态、块数、文本摘要哈希和检查结果，不含正文、查询明文或凭据。

客户端启动真实 stdio Server、发现四工具，读取公共演示三库：11 份 ready 文档共 **74 个原文块**全部分页读取；逐份执行一次真实已配置 Embedding 服务检索，均检索到对应文档，返回资源均属于当前库的 ready 文件。共 11 次真实查询 Embedding，不调用聊天模型，不重导数据。每份文件的名称、块数与 SHA-256 可在本地报告核对。

故意空 `广发基金产品.docx` 保持 failed / EMPTY_TEXT，读取返回 NOT_READY 且 isError=true；不存在文档返回 NOT_FOUND，非法 topK 返回 INVALID_ARGUMENTS，均校验 isError。没有读取数据目录内 API 说明或修改文档状态。此验证证明真实检索／原文链路，不等同于基金事实回答质量评测或计费测量；未获得本轮 Embedding token 用量及费用。

## 未覆盖边界

- aktools / time 仅交付官方来源配置与组合 Skill，未安装或调用外部服务；免费公共上游的覆盖范围、限流与时效不由 PKMIA 保证，外部不可用时按 Skill 降级。
- 未在所有宿主中实测自动加载 Skill 或宿主 UI；实际协议验收使用官方 Python SDK 独立客户端。Skill 防注入规则不等于模型行为已通过对抗评测。
- 单次调用实时鉴权和现有 Service 所有权检查，不宣称数据库 RLS、审计防篡改、并发权限快照或撤回已返回内容。
- 模块 C 的金融质量集、负载／并发／故障专项、完整一键部署、Q-09 独立模型复现及答辩材料仍未完成。
