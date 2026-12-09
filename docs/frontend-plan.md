# PKMIA 前端模块规划方案

更新日期：2026-12-08。状态：**步骤 1～6、第 7.2 节浏览器验收及第 7.3 节四项体验优化均已完成并通过复测。**

本方案基于 [需求基线](requirements.md)、[验收矩阵](acceptance.md) 与已落地的 [D1-B 后端设计与运行](backend.md) 编写，严格覆盖首版 `P0-01`～`P0-08` 与 `P1-01`～`P1-04` 对前端的要求，不扩展首版外的新产品功能。方案已于 2026-12-08 获用户确认，交由下一步连续实现与浏览器验收。

## 当前实现与验证入口

- 模块 A 后续体验改进（2026-12-08）：新增按次提问的“深度思考”开关及单行省略的会话标题，验证见 [模块 A 验证补充](verification/d2-agentic-rag.md#补充深度思考开关与会话标题2026-12-08)。

- 前端代码：`services/web`；后端新增 `GET /auth/me`、`GET /sessions`、`GET /sessions/{id}/runs`，使用小迁移关联运行与助手消息。文件列表已包含元信息；未新增可选 logout 端点，退出清除本地会话 token。
- 启动：仓库根目录 `npm ci --ignore-scripts`、`npm run dev:web`；API 与 worker 另按 [后端运行](backend.md) 启动。迁移需先执行 `services/backend/.venv/bin/python -m pkmia.migrate`（工作目录 `services/backend` 时使用 `.venv/bin/python`）。
- 检查：`npm run test:web`、`npm run build:web`；后端完整 pytest 和真实代理联调见 [前端验证记录](verification/d1-frontend.md)。
- 当前第 7.2 节完整浏览器验收清单已逐项通过，验证结果与最小修复复测见 [前端验证记录](verification/d1-frontend.md)。

---

## 1. 最小前端技术栈选型及取舍（已确认）

### 1.1 建议选型

| 维度 | 建议方案 | 采用理由 |
| --- | --- | --- |
| 框架与构建 | **React 19 + TypeScript + Vite** | 生态成熟、启动与热更新快、与已有 Node 24 环境兼容，纯 CSR 足以覆盖本项目的本地演示与容器部署。 |
| 样式与图标 | **Tailwind CSS + Lucide React** | 原子化样式便于快速做出克制、干净、统一的视觉界面，避免重型组件库默认风格厚重和样式覆写成本。 |
| 文本与表格渲染 | **`react-markdown` + `remark-gfm`** | 金融定期报告对比高度依赖 Markdown 表格、列表与段落；默认转义 HTML，**严禁启用原始 HTML 渲染**，防止上传文档或模型输出触发 XSS。 |
| 网络与流式通信 | **原生 `fetch` + `ReadableStream` + `AbortController`** | 原生 `EventSource` 不支持 `POST` 请求体与 `Authorization: Bearer` 请求头；`fetch` 配合 `AbortController` 可同时满足 SSE 解析与主动取消。 |
| 状态管理 | **React 内置状态（`useState` / `useReducer` / `Context`）** | 当前仅登录态、知识库/目录树、会话与流式运行四类状态，不引入 Redux、Zustand 或 React Query 等额外心智负担。 |
| 本地联调与部署 | **Vite 开发代理 `/api` → `http://127.0.0.1:8000`** | 开发期规避浏览器跨域；后续收敛部署时可由同源反代或静态托管统一转发，无需在后端放开宽泛 `*` CORS。 |

### 1.2 替代方案与接受的代价

- **备选 A：Next.js（SSR/App Router）** — 未建议。本项目为登录后操作的个人知识工作台，无 SEO 需求，引入 SSR 会增加 Node 服务端运行时与部署复杂度。
- **备选 B：Ant Design / MUI 等重型组件库** — 未建议。包体与主题定制成本较高；本项目的弹窗、树、抽屉和表格结构明确，用 Tailwind + 少量无障碍基础组件（或轻量 headless 原语）更简洁可控。
- **备选 C：无构建静态 HTML + 原生 JS** — 未建议。任意层级目录树、SSE 流式拼接、内联引用角标替换与多状态表单在无类型约束下极易出现状态失同步。
- **接受的代价**：使用 Tailwind 需自行维护少量基础交互组件（如 Modal、Drawer、Toast），且树形目录与 SSE 解析需补齐针对性单元测试。

### 1.3 视觉与色彩协调规范（建议）

面向公募基金产品资料与定期报告核对场景，采用**克制、清爽、低疲劳度的浅色金融投研工作台风格**：

- **底色与层级**：页面主背景采用柔和浅石板灰 `#F8FAFC`，侧栏 `#F1F5F9`，主内容与卡片纯白 `#FFFFFF`，分隔线与边框 `#E2E8F0`（避免高对比黑框）。
- **文字与主色**：主正文 `#0F172A`，次要元信息 `#64748B`；主品牌与选中强调色使用沉稳金融蓝 `#1D4ED8`（悬停 `#1E40AF`，浅底 `#EFF6FF`）。
- **低饱和语义状态色**：
  - `queued`（排队中）：浅琥珀底 `#FEF3C7` / 文字 `#92400E`
  - `processing`（解析中）：浅天蓝底 `#E0F2FE` / 文字 `#075985`（配轻量脉冲圆点）
  - `ready`（已就绪）：浅翠绿底 `#DCFCE7` / 文字 `#166534`
  - `failed`（失败）：浅珊瑚红底 `#FEE2E2` / 文字 `#991B1B`
- **阅读与数字排版**：正文字号 `14px`、行高 `1.65`；金融费率、净值、日期与页码统一使用 `tabular-nums` 等宽数字对齐；引用角标使用浅蓝圆角胶囊 `[1]`，鼠标悬停显示文档名与位置摘要，点击唤起右侧原文抽屉。

---

## 2. 页面布局草图、导航与关键操作流程

### 2.1 整体导航结构

采用 **“独立登录页 + 主工作台双视图（知识库管理 / 智能问答）+ 右侧按需滑出抽屉”** 结构，避免将目录树、文件表、聊天流和原文预览硬塞进同一屏造成拥挤。

```text
+----------------------------------------------------------------------------------+
|  PKMIA 知识库助手       [ 知识库管理 | 智能问答 ]           当前用户: demo  [退出] |
+----------------------------------------------------------------------------------+
```

### 2.2 视图 A：知识库管理（Knowledge Base）

```text
+------------------------+---------------------------------------------------------+
| 知识库            [+新建]| 面包屑: 易方达产品库 / 2025季报              [上传] [+目录] |
|  ● 易方达产品库         |---------------------------------------------------------|
|  ○ 公开技术资料         | 筛选: [全部|排队|解析中|就绪|失败]    [刷新状态]          |
|------------------------+---------------------------------------------------------|
| 目录树（任意层级）      | 文件名 / 元信息标签        状态      操作               |
|  ▾ 全部文件             | ------------------------------------------------------- |
|    ▸ 基金产品资料概要    | 某混合A_2025Q3.pdf        [已就绪]  原文 重命名/移动 删 |
|    ▾ 2025季报           |   005827 · A类 · 2025Q3                                |
|      ▸ Q3定期报告       | 费率说明.docx             [解析中]  重命名/移动 删      |
|                        | 扫描测试.pdf              [失败]    重试 重命名/移动 删  |
|  (目录行悬浮: +子目录/  |   原因: OCR_REQUIRED（当前仅支持文本型PDF）             |
|   重命名/移动)          |                                                         |
+------------------------+---------------------------------------------------------+
                                       (点击“原文”或文件名 → 右侧滑出 420px 原文抽屉)
```

### 2.3 视图 B：智能问答（Research Chat）

```text
+------------------------+-------------------------------------+-------------------+
| 会话列表         [+新会话]| 当前范围: [× 易方达产品库] [+加库]   | 右侧抽屉(按需展开) |
|  ● A/C份额费率对比      |-------------------------------------| 引用核查 / 原文    |
|  ○ 2025Q3持仓变化       | [用户] 对比A类与C类管理费与销售服务费 |-------------------|
|                        |                                     | 快照: 某混合.pdf   |
|------------------------| [助手]                              | 当前名称: 同上     |
| 问答知识库范围（多选）   |  ▾ 工具调用轨迹 (3步 · 全部成功)     | 位置: 第3页        |
|  [✓] 易方达产品库       |    1. 列出文件 · 易方达产品库 (成功) |-------------------|
|  [ ] 公开技术资料       |    2. 检索片段 · "A类 C类 费率" (4条)| (原文块正文内容...) |
|                        |    3. 读取原文 · 某混合.pdf (成功)   |                   |
|                        |                                     | [加载后续原文块]   |
|                        |  根据产品资料概要，A类份额管理费为... |                   |
|                        |  [1]，C类销售服务费为...[2]。        | (若已删: 显示墓碑  |
|                        |  +-------------------------------+  |  提示与历史快照)   |
|                        |  | 参考来源 (已去重聚合)          |  |                   |
|                        |  | [1] 某混合.pdf · 第3页         |  |                   |
|                        |  | [2] 费率说明.docx · 表格第2行   |  |                   |
|                        |  +-------------------------------+  |                   |
|                        |-------------------------------------|                   |
|                        | [ 输入问题... Enter发送 ] [发送/停止] |                   |
+------------------------+-------------------------------------+-------------------+
```

### 2.4 关键操作流程

1. **登录与双用户隔离演示**：进入登录页输入预置账号（如 `demo` / `demo2`）→ 调用 `POST /auth/login` → 顶栏展示当前用户名 → 退出切换另一账号验证知识库、文件、会话完全不可见。
2. **建库、建目录与上传入库**：在视图 A 创建知识库 → 创建多级子目录 → 点击“上传”选择 PDF/DOCX/TXT（可选填基金代码、份额、报告期、来源 URL、发布时间）→ 列表出现 `queued`/`processing` 并自动轮询至 `ready`（或 `failed` 后展示原因并支持点击“重试”）。
3. **多库问答、轨迹与引用核查**：切到视图 B → 勾选 1 个或多个知识库 → 提问并实时接收流式文本与工具调用轨迹 → 点击正文 `[1]` 角标或底部来源卡片 → 右侧抽屉加载 `GET /citations/{id}` 核对原文，必要时点击“加载后续原文块”。
4. **删除与墓碑验证**：回到视图 A 删除文档 → 立即检索/追问不再命中该文档 → 回到历史会话点击原引用 `[1]`，右侧抽屉明确提示“来源文档已删除，正文不可用（保留历史名称与位置快照）”。

---

## 3. 多库、多层目录、文件管理、解析状态与重试

1. **多知识库管理**：
   - 左侧列表展示当前用户全部知识库，提供“新建知识库”弹窗（校验 1～255 字符）。
   - 严格对齐现有后端：当前无删除/重命名知识库接口，前端不虚构对应按钮。
2. **任意层级目录树（`P0-01`）**：
   - 选中知识库后拉取 `GET /knowledge-bases/{id}/folders`，前端根据 `parent_id` 递归构造任意深度目录树（仅限制视觉缩进上限防止极端深层溢出，不限制逻辑层级）。
   - 支持在根目录或任意目录节点创建子目录；支持节点“重命名 / 移动”（选择新父目录，前端过滤掉自身及子孙节点作为可选目标，同时兜底处理后端 `409 FOLDER_CYCLE`）。
   - 同样严格对齐后端：当前无删除目录接口，前端不虚构删除目录入口。
3. **文件上传、去重与元信息（`P0-02`）**：
   - 支持点击选择或拖拽上传 `.pdf`、`.docx`、`.txt`；前端预校验后缀和 `20 MiB` 上限（并保留后端 `415 UNSUPPORTED_FORMAT` / `413 FILE_SIZE` 兜底提示）。
   - 表单提供可选的**折叠元信息区**，字段严格匹配后端白名单：`fund_code`（基金代码）、`share_class`（份额类别，如 A/C）、`report_period`（报告期）、`source_url`（公开来源 URL）、`published_at`（发布日期）；留空字段不传，不伪造未知值。
   - 当上传返回 `deduplicated: true` 时，弹出明确轻提示：“该库已存在相同内容文档，已直接复用已有记录（未重复入库）”，并高亮定位到对应文件。
4. **文件列表、状态轮询、重试与操作（`P0-02`、`P0-03`）**：
   - 点击目录树节点按 `folder_id` 过滤当前库文件（“全部文件”显示全库，根目录显示 `folder_id === null`）。
   - 解析状态映射：`queued`（排队中）、`processing`（解析中）、`ready`（已就绪）、`failed`（失败）。当当前视图存在 `queued` 或 `processing` 文件时，每 `2.5s` 自动静默轮询刷新列表；所有文件进入终态或切换视图后自动停止定时器，同时提供手动“刷新”按钮。
   - 失败文档在行内展示友好错误说明（映射 `OCR_REQUIRED`、`ATTEMPTS_EXHAUSTED`、格式/解析错误码），并提供“重试”按钮调用 `POST /documents/{id}/retry`；重试成功后状态回到 `queued` 并重启轮询。
   - 支持“重命名 / 移动”（可改名、换同库目录或**跨库移动**，跨库若遇 `409 DUPLICATE_IN_TARGET` 提示目标库已存在同内容文件）和二次确认“删除”（调用 `DELETE /documents/{id}`，删除后立即从列表移除）。
   - 对 `ready` 文档提供“查看原文”入口，在右侧抽屉通过 `GET /documents/{id}/blocks?startBlock=0&maxBlocks=20` 分块阅读，支持根据 `nextBlock` 按钮继续加载。

---

## 4. 多轮流式聊天、工具轨迹、引用与原文查看

1. **会话与知识库范围控制（`P0-04`、`P0-06`）**：
   - 每次提问必须绑定至少 1 个（最多 20 个）已选知识库 `knowledgeBaseIds`；未选库时禁用发送并引导勾选。
   - 发送首条问题时若当前未创建会话，自动调用 `POST /sessions` 创建并切换至该会话；后续追问复用同一 `sessionId`，由后端维护多轮历史与指代消解。
   - 历史列表及当前会话标题单行省略，悬停保留完整标题；不截断已保存的问答正文。
   - 输入区“深度思考”默认关闭，将 thinkingEnabled 随本次提问发送；生成中及模型不支持时禁用，开启提示可能增加耗时/用量。刷新页面或退出登录后恢复关闭。
2. **流式协议解析与增量渲染（`P0-07`）**：
   - 使用 `fetch('/api/sessions/{id}/runs', { method: 'POST', headers: { Authorization, 'Content-Type': 'application/json' }, body, signal })` 发起流式请求，从响应头读取 `X-Run-ID`。
   - 逐块解码 UTF-8 文本，按 `\n\n` 拆分 SSE 帧，提取 `data: ` 后的 JSON 并按 `sequence` 顺序消费五类事件：
     - `run_started`：初始化当前助手消息占位与轨迹面板；
     - `turn_started`：在轨迹时间线新增“第 N 轮推理”；
     - `tool_finished`：向轨迹追加工具步骤卡片，同时缓存该步骤返回的 `citations` 元数据字典（`citationId -> { documentId, versionId, name, locator }`），用于在流式过程中即时展示引用提示；
     - `text_delta`：追加增量文本并渲染 Markdown；
     - `run_finished`：收敛状态（`completed` 或 `failed` + `errorCode`）、记录可选 `usage`（`usage` 为 `null` 时隐藏或显示“未统计”，不显示零费用）。
3. **工具调用轨迹面板（`P0-07`、`P1-01`、`P1-03`）**：
   - 展示结构清晰的时间线：工具名称映射（`search_chunks` → 检索片段、`list_files` → 列出文件、`read_document` → 读取原文）、状态徽章（成功/失败）、脱敏后的 `querySummary`、命中证据条数、失败时的 `error.code`。
   - 多步分解与工具失败降级过程在轨迹中天然可见；流式进行中自动展开，结束后可一键折叠，保持对话流清爽。
4. **引用聚合与内联跳转（`P0-07`、`P1-04`）**：
   - 后端已在工具执行层对相同 `(documentId, versionId, blockId)` 复用同一 `citationId`，并在回答正文嵌入 `[cite:UUID]`。
   - 前端对每条助手消息解析所有 `[cite:UUID]`，按**首次出现顺序**去重编号为 `[1]`、`[2]`…；同一 `UUID` 在正文多次出现时显示相同编号，实现内联与底部“参考来源”列表的严格一致聚合。
   - 若回答中包含同一文档的不同块（不同 `citationId`），底部来源列表保留各自独立编号并展示各自页码/位置，避免误合并不同证据。
5. **原文核查抽屉（`P0-07`）**：
   - 点击任意 `[1]` 或来源卡片，调用 `GET /citations/{citationId}`：
     - `available: true`：展示原文块正文、定位（如页码/行号/段落）、文档当前名称（若与历史快照 `snapshot.name` 不同，明确标注“原名：xxx，现名：yyy”），并提供“向后阅读原文块”按钮调用 `GET /documents/{id}/blocks`。
     - `available: false`：展示柔和灰底墓碑卡片，显示 `snapshot` 中的历史文档名与位置，明确说明“该来源文档已被删除，原文不再可用”。

---

## 5. 加载、空数据、失败、取消和冲突状态

| 场景分类 | 具体状态 / 错误码 | 前端表现与处理策略 |
| --- | --- | --- |
| **加载态** | 列表/目录/原文/历史加载 | 局部骨架屏或按钮内联 Loading，不阻塞整页交互；流式输出中显示光标与“正在思考 / 正在调用工具”状态条。 |
| **空数据** | 无知识库 / 空目录 / 无会话 / 检索无结果 | 居中轻量空状态插画/图标 + 一句明确引导（如“创建一个知识库并上传基金 PDF/DOCX/TXT 开始核对”）。 |
| **鉴权失效** | `401 UNAUTHORIZED` | 清除本地 token 与敏感状态，弹出“登录已过期，请重新登录”提示并跳回登录页。 |
| **权限/不存在** | `404 NOT_FOUND` | 统一提示“资源不存在或无权访问”，不猜测或泄露他人资源存在性；若当前选中库/会话失效则自动重置选中态。 |
| **模型与运行失败** | `TIMEOUT`、`MODEL_INCOMPLETE`、`EMPTY_ANSWER`、`STEP_LIMIT`、`TOOL_BUDGET`、`OUTPUT_LIMIT`、`CONTEXT_LIMIT`、`INVALID_CITATION`、`INTERRUPTED`、`RUN_FAILED` | **绝不将失败回答伪装为正常完成**：保留已收到的部分文本，在消息底部渲染醒目的淡红提示条，展示中文原因与错误码，允许用户修改问题或直接重新提问。 |
| **主动取消** | 用户点击“停止生成” | 调用 `AbortController.abort()` 中断流式连接；前端立即标记该条回答为“已取消（部分内容）”，并在发送按钮上施加短时保护（如 800ms 或捕获 `409` 时提示“上一轮正在收敛，请稍候重试”）。 |
| **并发与状态冲突** | `409 SESSION_BUSY` / `FOLDER_CYCLE` / `DUPLICATE_IN_TARGET` / `INVALID_STATE` / `NOT_READY` | 行内或 Toast 明确反馈具体冲突语义（如“当前会话已有运行中的任务，请等待完成或取消”、“不能将目录移动到其子目录下”、“目标知识库已存在相同内容文档”、“仅失败状态的文档可重试”、“文档尚未就绪，暂无法阅读原文”）。 |
| **上传限制** | `413 FILE_SIZE` / `415 UNSUPPORTED_FORMAT` / `INVALID_METADATA` / `OUTPUT_LIMIT`（>100 文件） | 上传弹窗内红字提示具体限制（最大 20 MiB、仅支持 PDF/DOCX/TXT、元信息字段长度限制等）；文件数超限给出明确说明。 |
| **网络断开** | `fetch` 抛网络异常 / 流意外提前结束（未收到 `run_finished`） | 提示“与后端服务连接中断，请确认后端 API 正在运行”，已输出文本标记为“连接中断（未完成）”。 |

---

## 6. 页面操作与现有 API 对应表及接口缺口

### 6.1 现有 API 对应表

| 页面模块 | 用户操作 | 对应后端 API | 请求要点 | 响应与前端处理 |
| --- | --- | --- | --- | --- |
| 登录 | 账号密码登录 | `POST /auth/login` | JSON `{ username, password }` | 取 `access_token` 存入 `sessionStorage`/`localStorage`（仅令牌，不存密码） |
| 知识库 | 加载库列表 | `GET /knowledge-bases` | `Bearer` | 渲染 `[{ id, name }]` |
| 知识库 | 新建知识库 | `POST /knowledge-bases` | `{ name }` | `201` 返回 `{ id, name }`，追加并选中 |
| 目录 | 加载目录树 | `GET /knowledge-bases/{kb}/folders` | `Bearer` | 扁平 `[{ id, parent_id, name }]` 组装递归树 |
| 目录 | 新建目录/子目录 | `POST /knowledge-bases/{kb}/folders` | `{ name, parentId }` | `201` 返回 `{ id }`，刷新目录树 |
| 目录 | 重命名/移动目录 | `PATCH /folders/{id}` | `{ name, parentId }` | 刷新目录树；处理 `409 FOLDER_CYCLE` |
| 文件 | 列出库内文件 | `GET /knowledge-bases/{kb}/documents` | `Bearer` | 渲染 `files[]`（`id, name, status, folder_id, version_id, version_no, error_code`） |
| 文件 | 上传文件 | `POST /knowledge-bases/{kb}/documents` | `multipart/form-data`：`file`, `folderId?`, `metadata` JSON 字符串 | `202` 返回 `{ id, status, deduplicated }`；提示去重或启动状态轮询 |
| 文件 | 查看文件详情/元信息 | `GET /documents/{id}` | `Bearer` | 获取 `metadata`、`status`、`error_code`、`current_version_id` |
| 文件 | 重命名/移动文件 | `PATCH /documents/{id}` | `{ name, knowledgeBaseId, folderId }` | 刷新列表；跨库冲突处理 `409 DUPLICATE_IN_TARGET` |
| 文件 | 删除文件 | `DELETE /documents/{id}` | `Bearer` | 幂等删除，移出列表 |
| 文件 | 失败重试 | `POST /documents/{id}/retry` | `Bearer` | 仅 `failed` 可调；成功后置 `queued` 并开启轮询 |
| 原文 | 阅读文档原文块 | `GET /documents/{id}/blocks` | `startBlock`, `maxBlocks` (1~20) | 渲染 `blocks[]` 与 `locator`，根据 `nextBlock` 翻页 |
| 检索 | 可选检索调试/快捷查片段 | `GET /search` | `query`, 重复 `knowledgeBaseIds`, `topK` | 返回 `chunks[]` 与 `scoreType: "rrf"`（可选在知识库页提供轻检索框或仅由问答工具驱动） |
| 会话 | 新建会话 | `POST /sessions` | `Bearer` | `201` 返回 `{ id }` |
| 会话 | 加载历史消息 | `GET /sessions/{id}/messages` | `Bearer` | 渲染 `[{ id, ordinal, role, content, status }]` |
| 问答 | 流式提问 | `POST /sessions/{id}/runs` | `{ question, knowledgeBaseIds }` | `text/event-stream`，解析 5 类事件与响应头 `X-Run-ID` |
| 轨迹 | 回放单次运行事件 | `GET /runs/{id}/events` | `Bearer` | 返回有序事件数组用于还原工具轨迹 |
| 引用 | 核查引用与原文 | `GET /citations/{id}` | `Bearer` | 展示 `snapshot`、`currentName`、`block` 或 `available: false` 墓碑 |

### 6.2 接口缺口清单（已确认随前端前序步骤补齐 A 类最小缺口）

#### A. 建议必补的最小后端缺口（仅 3 个只读/轻端点，不动核心业务逻辑）

1. **缺少 `GET /sessions`（当前用户会话列表）**
   - **影响**：目前仅有 `POST /sessions` 与 `GET /sessions/{id}/messages`。用户刷新浏览器、更换设备或切换预置账号（`demo` ↔ `demo2`）后无法列出该账号的持久会话。
   - **最小补齐建议**：新增 `GET /sessions`，仅查询当前 `owner_id` 的会话，按最近活动时间倒序返回 `id`、首条用户消息摘要（标题）与最近一次使用的 `knowledgeBaseIds`。
2. **缺少会话消息与 `runId` 的关联（导致刷新后无法回放历史工具轨迹）**
   - **影响**：`GET /sessions/{id}/messages` 目前仅返回 `id, ordinal, role, content, status`，不含对应的 `run_id`。页面刷新后虽能显示历史文字和解析 `[cite:UUID]`，但无法得知该条回答对应的 `run_id`，从而无法调用 `GET /runs/{id}/events` 回放历史工具调用轨迹。
   - **最小补齐建议**：新增 `GET /sessions/{id}/runs`（返回该会话按时间序的 `id, state, error_code, started_at, finished_at, knowledge_base_ids`），或在 `GET /sessions/{id}/messages` 中为助手消息附带对应 `runId`（若不改表结构，按会话内 `agent_runs` 顺序或时间窗映射，或补充极小迁移关联）。
3. **缺少 `GET /auth/me`（及可选 `POST /auth/logout`）**
   - **影响**：`POST /auth/login` 仅返回 `access_token`，刷新页面时前端无法向服务端确认 token 是否有效以及当前登录用户名（演示双用户隔离时顶栏需准确展示身份）。
   - **最小补齐建议**：新增 `GET /auth/me` 返回 `{ id, username }`；可选新增 `POST /auth/logout` 删除当前 `auth_tokens` 记录（不补时前端清除本地 token 亦可退回登录页）。

#### B. 可选增强项（不阻塞首版验收，可按需决定）

4. **同源代理与 CORS**：`api.py` 当前无 `CORSMiddleware`。建议开发期由 Vite `/api` 代理转发，生产期由同源反代转发，**无需开放宽泛 CORS**；若需支持异源直连，再由后端按环境变量白名单配置 `CORSMiddleware`。
5. **`GET /knowledge-bases/{kb}/documents` 列表扩展字段**：当前列表不返回 `metadata`、`size_bytes`、`media_type`。若希望文件列表行直接展示“基金代码 / 份额 / 报告期”标签而不逐条请求 `GET /documents/{id}`，只需在 `service.files()` 的 SQL `SELECT` 中追加 `v.metadata, d.size_bytes, d.media_type`。
6. **目录/知识库删除与重命名**：当前后端未提供 `DELETE /folders/{id}`、`DELETE /knowledge-bases/{id}`、`PATCH /knowledge-bases/{id}`。按 `P0-01` 首版验收矩阵，文件删改移与多层目录创建/移动已覆盖核心要求；**建议首版暂不新增此类后端删除级联接口，前端也不展示对应按钮**，避免引入新的级联删除边界风险。

---

## 7. 分步实施顺序与可操作的浏览器验收清单

### 7.1 建议实施顺序（交由 Codex Sol 连续执行）

建议将前端代码放在 `services/web`（或 `apps/web`，待实现前与仓库目录约定对齐）：

1. **步骤 1（前序最小后端补齐，经用户确认后执行）**：补齐 `GET /auth/me`、`GET /sessions`、会话到 `runId` 的查询接口（及可选列表 `metadata` 字段），补充对应 pytest 集成测试并保证原有 19 项测试全绿。
2. **步骤 2（工程脚手架与基础设施）**：初始化 React + TypeScript + Vite + Tailwind 工程，配置 `/api` 代理到 `127.0.0.1:8000`；封装统一 HTTP 客户端（自动注入 Bearer token、统一解析 `{ error: { code } }` 与 `401` 跳转）及纯函数 SSE 帧解析器、引用去重编号器、目录树构造器（配 Vitest 单元测试）。
3. **步骤 3（登录与工作台外壳）**：实现登录页、顶栏双视图切换与当前账号展示、登出清理。
4. **步骤 4（视图 A：知识库、目录与文件管理）**：实现库列表与新建、任意层级目录树（新建/重命名/移动）、文件上传（含可选金融元信息与去重提示）、状态轮询、失败原因展示与重试、重命名/跨库移动、二次确认删除及右侧原文块阅读抽屉。
5. **步骤 5（视图 B：流式问答、工具轨迹与引用抽屉）**：实现会话列表与新建、多库勾选范围、多轮流式问答与取消、实时工具轨迹时间线、内联去重引用角标 `[1]` 与底部聚合来源卡片、右侧引用核查与已删来源墓碑抽屉。
6. **步骤 6（视觉收敛与浏览器实测验收）**：统一间距/色彩/表格排版与空态/错误态文案；启动本地后端 API、worker 与前端开发服，逐项执行下方浏览器验收清单并保留截图与测试记录。

### 7.2 可操作的浏览器验收清单

在本地启动 `db`、FastAPI（`:8000`）、`worker` 与前端开发服后，在真实浏览器按以下清单逐条核验：

| 序号 | 对应需求 | 浏览器操作步骤 | 预期可观察结果 |
| --- | --- | --- | --- |
| 1 | P0-01 | 用 `demo` 登录，创建 2 个知识库（如“基金库”“测试库”）；在“基金库”下连续创建 3 层以上嵌套目录，对子目录执行重命名与移动（并尝试把父目录移入子目录）。 | 顶栏显示 `demo`；3+ 层目录树正常折叠展开；重命名与移动生效；循环移动给出明确 `FOLDER_CYCLE` 冲突提示。 |
| 2 | P0-02 | 在“基金库”分别上传公开文本型 PDF、DOCX、TXT（填写基金代码/份额/报告期），同时上传一个空白/损坏 PDF 或超限格式文件，并重复上传同一份 TXT。 | 3 种合法文件经历 `queued` → `processing` → `ready`（自动轮询更新）；重复 TXT 提示“已去重复用”；失败样本显示 `failed` 与明确原因（如 `OCR_REQUIRED`），点击“重试”后重新进入 `queued`。 |
| 3 | P0-01 / P0-03 | 对一份文档执行重命名与目录移动；再在“测试库”上传一份 TXT，检索确认命中后将其删除，刷新页面并重启后端/浏览器重登。 | 重命名/移动后列表更新且原文可读；删除后立即从列表消失且新提问无法检索到该文档内容；重启后未删除的库、目录、文件和历史会话均完整保留。 |
| 4 | P0-04 / P0-06 | 在智能问答页先仅勾选“基金库”提问基金费率；再切换勾选“基金库 + 测试库”提问；随后连续追问“它的 C 类份额呢？”验证指代。 | 回答严格遵守所选库范围；工具轨迹显示模型自主调用 `search_chunks`/`list_files`/`read_document`；多轮追问正确承接上文基金实体。 |
| 5 | P0-07 / P1-04 | 观察回答到达过程，检查正文内联 `[1]` 角标与底部参考来源列表；点击角标打开右侧抽屉，点击“加载后续原文块”。 | 文本逐字流式到达，Markdown 表格排版清晰；重复引用复用同一编号不重复堆砌；抽屉显示原文块正文与页码/段落位置，且可继续翻块。 |
| 6 | P0-03 / P0-07 | 删除上述回答引用过的其中一份文档，返回历史会话刷新页面并再次点击原引用 `[1]`。 | 历史回答文本与快照名称保留；右侧抽屉提示“来源文档已删除，正文不可用”，不出现崩溃或白屏。 |
| 7 | P0-07 / P1-03 | 在流式输出中途点击“停止生成”；另构造一次模型异常或工具报错（如后端关闭或超时）并观察界面。 | 点击停止后流立即中止并标记“已取消（部分内容）”；异常场景显示明确错误提示条，不将半截内容标为已完成。 |
| 8 | P0-01 / 安全 | 退出 `demo`，改用 `demo2` 登录，检查知识库列表与会话列表；检查浏览器开发者工具网络面板与页面文本。 | `demo2` 看不到 `demo` 的任何知识库、文件和会话；前端请求与页面均不暴露模型 API Key、私有上游地址或未脱敏堆栈。 |

### 7.3 前端答辩体验优化收尾规格（已确认，交由 Codex Sol 实施）

在保持现有浅蓝金融投研基调（`#1D4ED8` / `#F8FAFC`）与已通过的功能契约不变的前提下，本轮收尾完成以下 4 项界面与交互优化：

1. **登录页品牌标识与背景层次**：
   - 使用已落地的本地透明底官方蓝标 `services/web/public/brand/efund-logo.png`（前端以 `/brand/efund-logo.png` 加载，不引入风景背景图、不热链外网图片）。
   - 在登录页左侧介绍区顶部展示官方蓝标（替代孤立的书本图标，与 `PKMIA · 个人知识管理助手` 自然组合），背景叠加柔和双点金融蓝光晕 + 极细浅蓝网格纹理及角落极低透明度（`opacity: 0.04～0.06`）品牌水印，提升投屏质感而不喧宾夺主。
2. **投屏友好字号放大（兼顾版面协调）**：
   - 全局 `:root` 基准字号由 `14px` 提至 `15px`，消除 `10px～11px` 极小字（次级辅助文字底线 `12px`）。
   - 登录页主标题 `h1` 提至 `48px`、副标题 `16px～18px`、登录卡片宽度微调至 `430px`（卡片标题 `24px`、标签/输入框 `14px～15px`、主按钮高度 `44px`）。
   - 主工作台侧栏宽度 `260px` → `280px`（目录树与导航文案 `14px`），问答正文 `.markdown` 提至 `15.5px～16px`（行高 `1.75`），表格、引用角标与原文抽屉文字同步协调放大；文件表操作列增加 `white-space: nowrap` 紧凑排布。
3. **主流 Chatbot 对话样式（去除“你”字标签）**：
   - 移除 `Answer.tsx` 中用户消息的 `"你"` 标签与助手消息的 `"PKMIA · 资料核对"` 纯文本标签。
   - 用户消息改为右对齐自适应宽度圆角气泡（`margin-left: auto; width: fit-content; max-width: 78%`，柔和浅蓝底 `#EFF6FF` + `#DBEAFE` 细边框）；助手消息保持左对齐无厚重边框的宽幅文档流排版，方便完整展示 Markdown 表格。
4. **Agent 执行进度状态面板（`AgentActivityPanel`）**：
   - 将现有 `<Trace>` 升级为顶部实时状态栏 + 可展开竖向时间线的两层结构：
     - **顶部状态栏**：运行中展示脉冲/旋转状态灯 + 动态阶段短语（如“正在第 N 轮推理…”、“正在调用工具…”、“正在生成核对结论…”）+ 前端实时耗时计时器；完成后自动折叠为一行紧凑摘要（轮次、工具调用次数、耗时、完成/失败/取消语义色）。
     - **展开态时间线**：复用现有 5 类 SSE 事件渲染带竖向连线与图标（检索/列目录/读原文）的步骤流；当 `turn_started` 已到而工具/文本尚未到达时显示进行中占位节点。
     - **前向兼容插槽（当前不伪造后端事件）**：在组件结构与事件类型中预留 `thinking_delta`（思维链折叠区）、`plan_updated`（顶部步骤清单）、`subagent_started` / `subagent_finished`（多 Agent 缩进子卡片）渲染槽位，待后续后端扩展 SSE 事件时即插即用。

完成上述 4 项修改后，复跑 `npm run test:web`（含更新 `Answer.test.tsx`）、`npm run build:web` 及浏览器登录页/工作台/问答复验截图，再按模块交付流程集中提交并推送。


实施结果（2026-12-08）：上述四项已落地，`Answer.test.tsx` 同步更新，14 项前端测试与生产构建通过，浏览器截图及边界见 [前端验证记录](verification/d1-frontend.md#第-73-节体验优化复测2026-12-08)。现有 SSE 只有工具完成事件，没有工具开始事件，因此显示“正在核对工具结果…”；不推测工具正在执行。实时耗时由前端计量，历史耗时取已有运行时间戳，缺失时显示“耗时未记录”。扩展插槽暂未定义后端协议，仅接收实际提供的可选字段。

### 7.4 智能问答侧边栏折叠布局与删除会话（2026-12-09，已实现并验证）

实施及验证结果见[前端验证记录](verification/d1-frontend.md#第-74-节侧栏折叠与删除会话2026-12-09)。以下保留本次实施规格。

目标：解决智能问答侧边栏“历史会话增多后将下方问答知识库范围挤出屏外”的布局痛点，并补齐“删除历史会话”能力；不改数据库迁移表结构，不引入新第三方依赖，不破坏既有 77 项后端与 18 项前端测试。

#### 1. 最小后端端点：`DELETE /sessions/{ident}`
- **位置**：`services/backend/pkmia/api.py`（复用现有 `User` 鉴权与 `Service.audit`）。
- **权限与并发保护**：
  1. 事务内 `SELECT id FROM sessions WHERE id=%s AND owner_id=%s FOR UPDATE`；不存在或属他人返回 `404 NOT_FOUND`。
  2. 沿用 `Runtime.begin` 的僵尸 run 清理口径（超 180 秒的 `running` 标为 `failed / INTERRUPTED`），随后若仍存在活动 `state='running'` 的 run，拒绝删除并返回 `409 SESSION_BUSY`。
- **零迁移外键安全删除顺序（同一事务内）**：
  1. `DELETE FROM run_events WHERE run_id IN (SELECT id FROM agent_runs WHERE session_id=%s)`
  2. `DELETE FROM agent_runs WHERE session_id=%s`（先于 `messages`，因 `agent_runs.message_id` 引用 `messages`）
  3. `DELETE FROM citations WHERE message_id IN (SELECT id FROM messages WHERE session_id=%s)`
  4. `DELETE FROM messages WHERE session_id=%s`
  5. `DELETE FROM sessions WHERE id=%s`
  6. `service.audit(c, u, 'delete_session', ident)`（仅写动作与会话 ID，不记正文；`audit_events` 无外键指向 `sessions`，历史审计保留）。
- **响应**：`200 {"id": "<uuid>", "status": "deleted"}`；已删会话再次 `DELETE` 返回 `404 NOT_FOUND`。同步在 `docs/backend.md` API 表补记该端点。

#### 2. 前端侧边栏可折叠独立滚动布局（`services/web/src/main.tsx`、`style.css`）
- 仅优化 `view === "chat"` 下的 `<aside>` 竖向空间分配（保持 `files` 视图与窄屏 `<=960px` 兼容）：
  - `<aside>` 保持 `display: flex; flex-direction: column; min-height: 0; overflow: hidden`（桌面端固定在视口内），将侧边栏分为三段：
    1. **上部：历史会话区**（`flex: 1 1 auto; min-height: 0; display: flex; flex-direction: column`；折叠时收缩为 `flex: 0 0 auto`）：标题栏左侧提供折叠/展开切换按钮（`ChevronRight` 旋转图标 + `aria-expanded`，默认展开，显示会话数），右侧保留“新建会话”按钮（`+`）；展开时仅 `.session-list` 内部 `overflow-y: auto` 独立滚动，绝不把下方知识库范围顶出屏幕。
    2. **中部：问答知识库范围区**（`flex: 0 0 auto; display: flex; flex-direction: column; max-height: 40%`；当历史会话折叠时可放宽至 `flex: 1 1 auto; max-height: none`）：标题栏同样提供折叠/展开按钮（默认展开，显示 `scope.length/20`），内部库勾选列表独立 `overflow-y: auto`，确保多会话场景下知识库范围始终常驻可见、一键勾选。
    3. **底部：`.side-footer`** 保持固定贴底。

#### 3. 前端删除会话交互（`main.tsx`、`ChatControls.tsx`、`core.ts`、`style.css`）
- **会话列表项**：每条会话改用容器行 `.session-item`（左侧 `<button>` 负责选中与单行省略标题 + `title` 悬停完整标题；右侧轻量化 `Trash2` 删除按钮，`aria-label="删除会话 <title>"`，`busy` 时禁用，常规低对比度、悬停／聚焦／选中态清晰可见，避免窄侧栏挤压标题）。
- **二次确认弹窗**：复用现有 `<Modal>`，新增 `ModalState` 分支 `{ kind: "delete-session"; session: Session }`，文案明确提示将删除该会话的对话记录与引用快照且不影响知识库原文档。
- **状态收敛**：
  - 删除成功：从 `sessions` 中移除；若删除的是当前选中会话，递增 `epoch.current`、重置 `session("")`、`messages([])`、`reading(null)`、`loading(false)` 回到新建会话态；若删的是非当前会话，当前聊天视图不受影响。
  - 冲突／异常：调用 `api.del('/sessions/' + id)`，捕获 `SESSION_BUSY` 等错误并通过现有 `toast` 显示友好中文提示（核对 `core.ts` `errorText` 映射）。

#### 4. 验证门禁（Sol 完成后自验）
- **后端 PG 测试**（`services/backend/tests/test_backend.py`）：覆盖本人删除会话（级联清理 messages/runs/events/citations 且保留 `audit_events` 与文档原件）、他人越权删除返回 `404`、运行中会话删除返回 `409 SESSION_BUSY`、重复删除返回 `404`。
- **前端 Vitest**（`services/web/src/ChatControls.test.tsx` 或独立侧栏组件测试）：覆盖历史会话区／知识库范围区折叠展开 `aria-expanded` 状态切换、删除按钮触发确认回调与 `busy` 禁用态。
- **回归命令**：`PKMIA_TEST_DB=1 services/backend/.venv/bin/python -m pytest services/backend/tests -q --tb=short`、`npm run test:web`、`npm run build:web`、`git diff --check`。完成后按规则提交并推送。
