# 阶段 1A：切块与混合检索双规模离线消融报告

日期：2026-12-09。本实验对应路线图 `R-01` 算法深化，聚焦**零聊天额度消耗**的离线检索与切块对照，检验公募基金语料从 11 份（74 块）扩充至 25 份（1,256 块，约 17 倍）时，不同切块策略与混合检索算法的召回、排序与耗时表现。

## 1. 语料、评测集与计量边界

- **Core 核心语料**：既有演示库 11 份 ready 文档、74 个原文块（只读快照，不改动演示库）。
- **Expanded 扩充语料**：Core 11 份 + 14 份新增公开基金文档（共 1,182 块、约 146 万字符，零解析报错），合计 **25 份文档、1,256 个原文块**。新增语料包含四类高难干扰：
  1. 超长招募说明书与完整年报（82～157 块/份，测试 2400 字硬切的语义稀释与截断）；
  2. 同标的 ETF vs LOF（易方达上证50 ETF 2025 年报 vs 上证50 LOF 2025 年报）；
  3. 同基金连续三年年报（易方达中证500 ETF 2023 / 2024 / 2025 年报）；
  4. 公募 vs 私募法规及高碎片 DOCX（《104 号运作管理办法》152 块仅 9,557 字，平均 63 字/块）。
- **评测集（32 题）**：16 道 Core 独立单轮检索题（直接对齐 [cases_fund_20.json](../../services/backend/eval/cases_fund_20.json) 块级金标准）+ 16 道 Expanded 高难检索题（见 [retrieval_ext_16.json](../../services/backend/eval/retrieval_ext_16.json)）。
- **公平口径（Small-to-Big）**：所有切块策略均按命中子块映射回父级 `source_block` 范围 `[start_block, end_block]` 并去重排名，在同一 `source_block` 粒度计算 `Hit@5`、`Recall@3/5/10`、`MRR@10` 与 `NDCG@5`。
- **模型与额度边界**：**0 轮聊天模型调用**（不触碰 45/45 共享聊天账本）。Embedding 使用既有 `qwen3-embedding-0.6b`（1024 维）并通过本地 SQLite 磁盘缓存避免重复嵌入（首次共 391 批 + 2 批 Query Instruction 对照）；外部重排对照使用既有 `/rerank`（`EFundGPT-reranker`），透明标注为外接重排接口，不宣称为自研算法。

## 2. 双规模核心对照结果

### 2.1 Core-74（16 题）→ Expanded-1256（32 题）规模退化与算法对比

| 规模与题数 | 切块策略 | 检索算法 | 块数 | Hit@5 | R@3 | R@5 | R@10 | MRR@10 | NDCG@5 | 均耗时 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Core-74 (16Q) | `baseline_1to1` | `dense_only` | 74 | 0.500 | 0.260 | 0.281 | 0.344 | 0.404 | 0.274 | 2.9 ms |
| Core-74 (16Q) | `baseline_1to1` | `pg_rrf_baseline`（原线上） | 74 | 0.750 | 0.365 | 0.479 | 0.656 | 0.479 | 0.400 | 2.7 ms |
| Core-74 (16Q) | `baseline_1to1` | `bm25_cjk_only`（自研） | 74 | 0.938 | 0.708 | 0.771 | 0.906 | 0.905 | 0.776 | 0.2 ms |
| Expanded-1256 (32Q) | `baseline_1to1` | `dense_only` | 1,256 | 0.281 | 0.115 | 0.141 | 0.213 | 0.228 | 0.144 | 26.9 ms |
| Expanded-1256 (32Q) | `baseline_1to1` | `pg_rrf_baseline`（原线上） | 1,256 | 0.406 | 0.164 | 0.229 | 0.326 | 0.246 | 0.182 | 43.6 ms |
| Expanded-1256 (32Q) | `fixed_window_600` | `pg_rrf_baseline` | 3,519 | 0.531 | 0.242 | 0.349 | 0.549 | 0.359 | 0.275 | 103.8 ms |
| Expanded-1256 (32Q) | `fixed_window_600` | `bm25_cjk_only` | 3,519 | 1.000 | 0.638 | 0.828 | 0.896 | 0.810 | 0.741 | 23.2 ms |
| Expanded-1256 (32Q) | `baseline_1to1` | `bm25_cjk_only` | 1,256 | 0.969 | 0.732 | 0.792 | 0.880 | 0.839 | 0.760 | 5.6 ms |
| Expanded-1256 (32Q) | `structure_parent_child` | `dense_only`（无指令 / 含指令） | 1,749 | 0.344 / 0.312 | 0.198 / 0.135 | 0.208 / 0.172 | 0.208 / 0.208 | 0.273 / 0.215 | 0.199 / 0.149 | 36.6 ms |
| Expanded-1256 (32Q) | `structure_parent_child` | `pg_rrf_baseline` | 1,749 | 0.438 | 0.203 | 0.260 | 0.411 | 0.308 | 0.221 | 55.3 ms |
| Expanded-1256 (32Q) | `structure_parent_child` | `bm25_cjk_only`（自研） | 1,749 | **1.000** | 0.768 | 0.891 | 0.932 | 0.862 | 0.772 | **8.5 ms** |
| Expanded-1256 (32Q) | `structure_parent_child` | `bm25_cjk + entity_align`（自研） | 1,749 | **1.000** | **0.836** | **0.904** | 0.948 | 0.833 | 0.761 | ~9 ms |
| Expanded-1256 (32Q) | `structure_parent_child` | `hybrid_20d_80b + entity`（自研融合） | 1,749 | 0.969 | 0.727 | 0.852 | **0.964** | 0.688 | 0.647 | ~45 ms |
| Expanded-1256 (32Q) | `structure_parent_child` | `hybrid + EFundGPT-reranker`（外接重排对照） | 1,749 | **1.000** | **0.852** | **0.924** | 0.945 | **0.924** | **0.836** | 477.6 ms |

## 3. 核心结论与根因解释

1. **规模放大 17 倍后原基线严重退化**：原线上 `pg_rrf_baseline` 的 `Recall@5` 从 Core-74 的 `0.479` 跌至 Expanded-1256 的 `0.229`。
2. **定位三大根因**：
   - **轻量稠密向量在同质金融模板上的实体塌缩**：`qwen3-embedding-0.6b` 在模板高度雷同的基金公告上容易混淆代码、份额（A/C）、年份（2023/2024/2025）与品种（ETF/LOF），即使叠加官方 Query Instruction 前缀，`dense_only` 的 `R@5` 仍仅为 `0.172`。
   - **PG `'simple'` 分词失效 + PDF 布局空格噪声**：`pypdf(extraction_mode='layout')` 在中文词内插入大量空格（如 `2025   年年度报告`、`第 十二 条`），且 PG `'simple'` 按空格分词，导致原关键词路在中文长问句上近乎失效。
   - **盲目高向量权重 RRF 引发负融合**：若向量权重高于词法权重（如 `0.55 / 0.45`），高噪声向量排名会把精确词法命中挤出 Top-5；切换为**词法主导（80/20）+ 金融实体对齐**后，Top-10 召回达到全场最高的 **`0.964`**（向量仍贡献了纯词法漏掉的语义泛化召回）。
3. **金融结构感知父子切块优于盲目小滑窗**：`fixed_window_600` 使块数膨胀至 3,519（2.8×）且拉低 `R@3` 与 `MRR@10`；`structure_parent_child` 合并碎片 DOCX/TXT 并按章节语义切分长 PDF，仅增加 1.39× 块数（1,749），在纯词法下即将 `R@5` 从 `0.792` 提升至 **`0.891`（+9.9%）**，叠加实体对齐达 **`0.904`**。
4. **外接重排的明确收益与代价**：在自研混合召回 Top-20 上叠加 `EFundGPT-reranker`，可将 `MRR@10` 推至 **`0.924`**、`NDCG@5` 推至 **`0.836`**、`R@5` 推至 **`0.924`**，代价是单次检索耗时由 ~9–45 ms 增至 ~478 ms。

## 4. 生产合入与验证

- 已将零外部依赖的 `structure_parent_child` 切块、PDF 布局空格清洗、中文词元化 `search_vector` 与词法主导混合融合（`0.80 * bm25 + 0.20 * dense + entity_alignment`）合入 [retrieval.py](../../services/backend/pkmia/retrieval.py)、[parsing.py](../../services/backend/pkmia/parsing.py)、[worker.py](../../services/backend/pkmia/worker.py) 与 [service.py](../../services/backend/pkmia/service.py)，零数据库表结构变更，完整保留前端原文引用契约。
- 原始本地缓存与明细 JSON 保存在被忽略目录 `artifacts/eval-retrieval/`，未修改现有演示库数据或聊天预算账本。


## 5. 阶段 1B：三档自适应复杂度路由（`route_query`）

针对 4 题消融暴露的“静态正则触发导致过度规划、耗时偏高”问题，在 [agent_plan.py](../../services/backend/pkmia/agent_plan.py) 实现零额外模型调用的确定性三档复杂度评分路由（`fast` / `single_plan` / `multi_agent`），并在 [runtime.py](../../services/backend/pkmia/runtime.py) 发射 `route_decided` 事件（记录 `tier`、`score`、`reasons`，直接供阶段 2 Trace 瀑布图展示）。

- **评分信号**：跨库（+2.5）、多目标实体/A·C 双份额（+2.0）、显式对比意图（+1.5）、合规/法规核查（+2.0）、≥4 核对维度（+1.0）、单文档/单份额限定折扣（-1.5）。
- **分档策略**：`< 2.0` 走 `fast`（直连 ReAct，零规划/核验延迟）；`[2.0, 3.5)` 走 `single_plan`（轻量规划 + 核验，禁用并行子代理扇出）；`≥ 3.5` 走 `multi_agent`（规划 + 并行子代理 + 核验）。
- **38 题全量路由对照**（Core 22 轮 + Expanded 16 题）：
  - 原静态正则：`PLAN = 10/38`、`FAST = 28/38`（全量非黑即白，且 `Q07-T1`、`Q08-T1`、`Q14-T2` 误触发多 Agent 规划）。
  - 自适应三档路由：`fast = 28`、`single_plan = 3`、`multi_agent = 7`——在 Core 22 轮上消除全部 3 处误规划（多 Agent 触发率下降 30%），完整保留 `Q06/Q09/Q10/Q11/Q12/Q13/Q16-T2` 全部 7 道真正跨文档/跨库难题的 `multi_agent` 路径，并将 3 道多条款法规题（`E14–E16`）精准分入轻量 `single_plan`。
- **回归验证**：`PKMIA_TEST_DB=1 .venv/bin/python -m pytest -q` 全部通过（**84 passed**，含新增三档路由回归单测）。
