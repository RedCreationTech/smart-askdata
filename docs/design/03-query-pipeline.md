# 03 查询执行链设计

> 原则: 模型负责理解, 程序负责执行; 权限必须在查询执行前验证; 所有答案必须可追溯。

## 1. 信任边界与职责划分

```
 Client (CLJS)
   │  HTTPS + SSE
   ▼
 Core API (Clojure) ─────────── 信任边界: 身份, 授权, 审批, 审计, 编排
   │ ① /plan          ▲ QueryPlan 候选
   │ ③ /execute (Approved Plan, 已签名)
   │ ⑤ /narrate
   ▼
 AI Plane (Python)  ─────────── 理解 (LLM) + 确定性执行 (编译/检查/运行)
   │
   ▼
 Database Connectors ──> ERP / MES / LIMS / CRM ...
```

| 步骤 | 执行方 | 是否使用 LLM |
|------|--------|-------------|
| ① 规划: 问题 → QueryPlan | AI Plane (LangGraph) | 是 |
| ② 审批: 校验 + 授权 + 注入行级策略 + 签名 | Core | 否 |
| ③ 编译: Approved Plan → SQL AST → SQL | AI Plane (SQLGlot) | 否 |
| ④ 执行: AST 安全检查 → 只读执行 → 结果校验 | AI Plane | 否 |
| ⑤ 叙述: 结果 → 结论文字 + 图表建议 | AI Plane | 是 (只读结果, 不能改数) |

Core 是编排者 (ADR-007): AI Plane 不能跳过 ② 直接执行, 因为 `/execute` 只接受 Core HMAC 签名过的计划。

## 2. 端到端时序

```
Client          Core                          AI Plane                    DB
  │ ask(q)       │                               │                          │
  │─────────────>│ 鉴权, 建 run, 取 active release │                          │
  │<─ stage:understanding                        │                          │
  │              │── POST /plan {q, history, release_id, user_ctx*} ──────>│
  │              │                               │ LangGraph 规划            │
  │              │<─────────────── QueryPlan + evidence ────────────────────│
  │              │ V1–V9 校验; 授权; 注入 row policy; 签名                    │
  │<─ plan (含 assumptions)                       │                          │
  │              │── POST /execute {approved} ──>│ compile → guard           │
  │<─ stage:querying                             │── SELECT (只读, 超时) ───>│
  │              │                               │<──────────── rows ────────│
  │              │<──── result + sql + stats ────│ 结果校验                  │
  │<─ sql, result                                 │                          │
  │              │── POST /narrate {plan, result}>│ LLM 叙述 + 数字核对       │
  │<─ answer (流式 token)                         │                          │
  │<─ done       │ 写 query_run trace, audit     │                          │
```
\* `user_ctx` 只含语言、部门名等上下文, 不含权限; 权限从不交给模型判断。

`intent = clarify / reject` 时在审批后直接返回 `clarify` / `answer(reject)` 事件, 不进入 ③。

## 3. 规划图 (LangGraph)

```
normalize ─> guard_input ─> link ─> retrieve ─> plan ─> validate ─┬─> ground ─> END (plan 或 “推荐 + 候选” 澄清)
                 │                                   ▲            │
                 └──> END(reject)                    └── retry ◄──┘ (≤2 次, 带错误码)
                                                                  └─> clarify ─> END
```

| 节点 | 输入 → 输出 | 实现要点 |
|------|------------|----------|
| `normalize` | 原问题 + 对话历史 → 独立问题 | 指代消解 ("那华北呢?" → 补全为完整问题); 全半角/繁简/数字规范化。LLM 小模型 |
| `guard_input` | 问题 → 放行 / reject | 规则 + 分类器: 写操作意图 (删除/修改/导出全部), 越界话题, prompt 注入特征 |
| `link` | 问题 → 候选链接 `evidence[]` | ① Term 精确/拼音匹配 ② 值索引 (Aho-Corasick 多模匹配 + 模糊) ③ 时间表达解析 (规则库, 不用 LLM) |
| `retrieve` | 问题 + 链接 → 上下文包 | 从 Release 取: 命中的指标/维度定义 + 可达维度 + 指标口径文本; 向量召回 Top-6 相似指标 (补漏, ✔ 已实现) 与历史好评问答 (few-shot, Phase 3) |
| `plan` | 上下文包 → QueryPlan JSON | LLM 结构化输出 (JSON Schema 约束解码); 提示词只包含上下文包中的对象, 模型看不到其他 ref |
| `validate` | QueryPlan → OK / 错误码 | 与 Core 相同的 V1–V9 (Python 实现, 共享契约测试) |
| `ground` | 模型计划 → 计划 / 澄清 | 模型选的指标必须有依据 (规则草稿、词典命中、对话历史), 否则转为以模型理解为 “推荐” 选项的澄清, 见 §4 (✔ 已实现) |
| `clarify` | 失败原因 → clarify 计划 | ambiguous term 直接生成选项; 其余情况给出最接近的 3 个候选 |

**上下文包 (context pack)** 是控制幻觉的关键: 模型只在一个小而精确的对象集合里做选择题, 而不是在整个 Schema 里做填空题。典型大小: 3–8 个指标, 10–30 个维度, ≤ 4 K tokens。

**确定性优先**: 时间表达式 ("上个月""近三个月""Q2""今年以来") 由规则解析器产出 `time.range`, LLM 输出若与之冲突, 以规则为准并记录 `assumptions.source = "rule"`。

## 4. 澄清策略

| 触发 | 条件 | 行为 |
|------|------|------|
| ambiguous term | 链接命中 `kind=ambiguous` 的同义词 | 必定澄清, 选项来自同义词目标 |
| missing value | 过滤值在值索引中无精确命中但有近似 | 字面相近 (≥ 一半汉字重合) 且相似度 ≥ 0.88 且候选唯一 → 直接过滤并写入 assumptions; 0.75–0.88 → 列出最多 5 个近似值 |
| missing metric | 词典没有命中指标 | 向量候选 ≥ 0.74 → 澄清 (最多 3 个, 与最高分相差 ≤ 0.12); 否则 reject(undefined_metric), suggestions 取相似度 ≥ 0.45 的指标 |
| 指标名带未识别的限定词 | “净收入”“含税收入”等紧贴指标名的未识别汉字 | 澄清, 选项按向量相似度排序并包含词典命中的指标 |
| low confidence | `confidence < 0.6` 或 retry 仍失败 | 展示模型理解 ("我理解为…"), 让用户确认或修改 |

**向量召回的实现 (2026-09)**: 本地模型 BAAI/bge-small-zh-v1.5 (fastembed/ONNX, 约 90 MB, 数据不出企业), 索引对象为指标与维度的名称和同义词、维度值 (含 value_labels 与值别名); 元数据库装了 pgvector 时向量存在 `askdata.vec_embedding` / `askdata.vec_doc` 并在库内做相似度检索, 否则退回内存索引。阈值按 demo 校准 (真同义 0.76–0.93, 无关说法最高 0.72), 换模型需用 `services/ai/tests/fixtures/recall.yaml` 重新校准 (环境变量 `ASKDATA_VECTOR_METRIC_MIN` 等可覆盖)。**原则: 指标从不因向量相似而静默替换** —— 实测 “不良率→收率 0.87”“净利润→净销售收入 0.77” 这类高分误配存在, 所以指标候选只用于澄清选项、拒答建议和大模型上下文 (`retrieved_by_similarity`), 维度值只在字面也相近时才直接使用且必写 assumptions。

**大模型不能替用户选定口径 (ground 节点, 2026-09)**: 混合模式下, 模型产出的计划通过校验后还要过 `ground` 检查 (`planner/graph.py`):
- 模型选的指标必须有依据: 规则草稿里的、词典命中的或对话历史里的。没有依据时 (如 “营业额”“订单量”“赚了多少钱”“卖得最好”), 模型的完整理解作为 **“推荐”选项** 放在澄清第一位, 其余是向量候选; 用户点选后直接执行, 不再调用模型。
- 规则因向量候选而澄清 (missing_metric / low_confidence) 时, 模型若也选择澄清, 沿用规则的原因与带完整 patch 的候选, 模型提到的指标排在前面, 选项标签统一用指标名、说明用口径文本; 模型的澄清问句保留。
- 维度值: 模型给出的值若**字面包含**用户的说法 (“感冒灵” → “康宁感冒灵颗粒”) 可直接使用并写入 assumptions; 否则同样只作为推荐选项。

DeepSeek (deepseek-chat) 实测 (2026-09-23, 本地 bge 向量召回开启): 验收集 25/25 (llm 模式连续 3 轮 75/75, 混合模式只有 1 题调用模型), 泛化集 20/20 (规则 17/20), 召回集 12/12; 单次调用 p50 约 1.8 s, 每题约 2.2 K 输入 token。没有 ground 时召回集只有 5/12 —— 模型会把 “订单量” 直接当成 “订单数”、把 “目标完成率” 当成 “目标达成率”, 结果看起来合理, 但口径是模型替用户定的。

默认值 **不** 触发澄清, 而是写入 `assumptions` 直接执行 (如未说时间 → 默认"本年至今"; 未说排序 → 指标降序)。原则: 能合理默认就执行并告知, 真正歧义才打断。

## 5. SQL 编译器

输入 Approved Plan + Release 快照, 输出每个数据源一条 SQL (MVP 只允许单数据源)。完全确定性, 同一输入必得同一 SQL (便于缓存与审计)。

### 5.1 编译步骤

1. **解析指标**: 把 ratio/derived 指标展开为原子 simple 指标集合 `{m1, m2, ...}`。
2. **分组**: 按"基础数据集 + 口径过滤"对原子指标分组, 每组生成一个 **聚合子查询 (CTE)**。
3. **JOIN 规划**: 每个 CTE 从基础数据集出发, 沿 many_to_one 关系找到所有维度/过滤所在的数据集 (BFS 最短路径, 多路径依 `role`), 生成 JOIN。
4. **过滤**: 用户过滤 + 注入过滤 + 指标口径过滤 + 时间范围 → WHERE; `having` → HAVING。
5. **合并**: 多个 CTE 按维度键 `FULL OUTER JOIN` 合并 (维度为空时 CROSS JOIN 单行)。
6. **二次计算**: 在外层计算 ratio (`NULLIF` 防除零)、derived 表达式、compare 列、share。
7. **排序与限制**: ORDER BY, LIMIT (不超过 `max_rows + 1`, 多取 1 行用于判断截断)。
8. **转写**: SQLGlot AST → 目标方言 SQL; 所有值通过绑定参数传入, 不做字符串拼接。

### 5.2 同比/环比的编译

同比不是在结果上移位, 而是对"当前范围"和"平移后范围"各算一次 CTE 再按维度键 JOIN:

```sql
WITH cur AS (
  SELECT pc.category_name AS product_category, SUM(l.amount_excl_tax) AS sales_revenue
  FROM sales_order_line l
  JOIN sales_order o ON o.order_id = l.order_id
  JOIN product p ON p.product_id = l.product_id
  JOIN product_category pc ON pc.category_id = p.category_id
  JOIN customer c ON c.customer_id = o.customer_id
  JOIN region r ON r.region_id = c.region_id
  WHERE o.status IN (:p1) AND r.region_name IN (:p2)
    AND o.order_date >= :p3 AND o.order_date < :p4
  GROUP BY pc.category_name
), prev AS ( /* 同上, 日期参数平移 1 年 */ )
SELECT COALESCE(cur.product_category, prev.product_category) AS product_category,
       cur.sales_revenue,
       prev.sales_revenue AS sales_revenue__prev,
       (cur.sales_revenue - prev.sales_revenue) / NULLIF(prev.sales_revenue, 0) AS sales_revenue__yoy_pct
FROM cur FULL OUTER JOIN prev ON cur.product_category = prev.product_category
ORDER BY cur.sales_revenue DESC NULLS LAST
LIMIT 101
```

MySQL 不支持 FULL OUTER JOIN, 由方言适配器改写为 `LEFT JOIN ... UNION ALL ... 反向 LEFT JOIN WHERE 左侧 IS NULL`。

### 5.3 时间计算

`relative / to_date` 在 Core 审批时以 `as_of` 为锚解析成绝对 `[start, end)`, 编译器只处理绝对区间。周以周一为起点, 季度为自然季度; 可在租户配置中改财年起始月 (Phase 4)。

## 6. Policy Guard (两道闸)

### 6.1 第一道: 计划级 (Core, 执行前)

| 检查 | 规则来源 | 失败行为 |
|------|----------|----------|
| 指标授权 | `metric_grant`: 角色 → 指标/指标标签 | reject(policy_denied), 不透露指标是否存在以外的信息 |
| 维度授权 | 维度 `sensitive` + `column_policy` | deny → reject; mask → 允许但结果脱敏 |
| 行级策略 | `row_policy`: 角色/用户属性 → 维度过滤模板, 如 `dim.region in ${user.regions}`; 可声明适用数据源 `scope` | 注入 `injected_filters`。计划涉及策略范围内的数据集但无法到达该维度时 **拒绝** (fail closed); 属性值为 `*` 表示不限制 |
| 数据源授权 | 角色 → 数据源 | reject |
| 频率与成本 | 用户每分钟问数上限, 单次预估扫描行数 (EXPLAIN) | 限流 / 要求缩小范围 |

**列级策略 (已实现, 2026-09)**: 每个维度对某用户的模式按角色依次取 “该角色的 `column_policy` → 所有角色的 `column_policy` (role 为空) → 维度的 `sensitive` 默认 (none = allow)”, 用户有多个角色时取最宽松的 (与指标授权 “任一角色允许即可” 一致)。计划里用到的维度 (分组、明细字段、筛选、排序、时间维度):
- `deny` → reject(policy_denied) “你没有查看“X”的权限”;
- `mask` → 可以分组、列出, 但 **不能用于筛选** (否则可以用筛选试探原值, 如按手机号过滤), 通过时写入 `approved.column_masks`;
- AI Plane 执行后、返回前按 `column_masks` 脱敏对应列 (11 位手机号保留前 3 后 4, 其余保留首尾少量字符: 张伟 → 张*), 并在列上标 `masked`; 原值不出 AI Plane, Core 存档、叙述、导出拿到的都是脱敏值; 叙述不对脱敏列给 “某某的趋势” 这类追问。答案卡片的权限标签同时说明注入的行级过滤与脱敏的列。

用户过滤与行级策略冲突时 (华东销售员问华北): 结果必为空。为避免"空结果"误导, Core 检测到用户过滤值被注入过滤完全排除时直接返回 `reject(policy_denied)` 并告知"你没有华北大区的数据权限"。

### 6.2 第二道: SQL 级 (AI Plane, 执行前最后一步)

对编译出的 SQL 重新用 SQLGlot 解析 (不信任编译器本身), 检查:

1. 语句类型只能是单条 `SELECT` (含 CTE), 禁止 `INTO`, `FOR UPDATE`, 多语句, 注释中的语句。
2. 引用的每张表/列都属于 Approved Plan 可达的数据集白名单。
3. 每个 `injected_filters` 条件都出现在每个访问对应数据集的查询块的 WHERE 中 (AST 级比对)。
4. 函数调用在白名单内; 无 `pg_sleep`, `load_file`, `dblink` 等。
5. 存在 LIMIT 且 ≤ 上限。

任何一条失败 → 不执行, 记录 `guard_violation` 审计事件 (这意味着编译器有 bug, 需告警)。

### 6.3 连接层兜底

- 数据源账号必须只读; 连接测试时尝试 `CREATE TEMP TABLE` / 检查 `has_table_privilege(..., 'INSERT')`, 有写权限则标记 `readonly_verified=false` 并禁止启用。
- 每次会话设置 `statement_timeout` (PG) / `MAX_EXECUTION_TIME` (MySQL) 与只读事务 (`SET TRANSACTION READ ONLY`)。

## 7. 执行与结果校验

- 连接池: 每个数据源独立池 (asyncpg / aiomysql), 默认 5 连接, 排队超时 10 s。
- 结果以 Arrow 表在 AI Plane 内部流转, 返回 Core 时序列化为列式 JSON (`{columns:[{name,type,ref,format}], rows:[[...]]}`), 超过 5 000 行时只返回前 5 000 行 + 服务端结果句柄 (导出用)。
- 结果校验 (在叙述前):
  - 空结果: 生成"无数据"答案并给出可能原因 (时间范围内无数据/过滤过严/权限限制)。
  - 截断: 行数 = LIMIT + 1 时标记 `truncated`。
  - 异常值: ratio 超过 [−10, 10] 倍、单值为 NULL 比例 > 50% 时加警示。
- 跨数据源 (Phase 2+): 各源分别执行下推后的聚合查询, 结果装入 DuckDB 内存表, 在 DuckDB 中完成 JOIN 与二次计算 (ADR-005)。

## 8. 叙述生成与数字核对

- LLM 输入: 问题、QueryPlan (含 assumptions)、指标口径文本、结果前 50 行 + 汇总统计; 输出: 1–3 句结论 + 图表建议 (`chart_type`, x/y/series 映射)。
- **数字核对**: 叙述中出现的每个数字都必须能在结果集或其派生 (求和/差/百分比, 允许四舍五入误差) 中找到; 找不到则替换为模板化叙述 ("华东大区 8 月销售收入为 1,234.5 万元, 同比 +12.3%")。
- 图表选择以规则为主, LLM 建议为辅:

| 结果形态 | 图表 |
|---------|------|
| 单值 | 指标卡 (含同比/环比) |
| 时间维度 × 1–3 指标 | 折线图 |
| 1 个类别维度 ≤ 12 个值 | 柱状图 (横向当标签长) |
| 占比 share | 环形图 (≤ 6 类) / 条形图 |
| 2 个维度 | 分组柱状图 / 透视表 |
| 明细 | 表格 |

## 9. 追溯 (Trace)

每个 Run 在 `query_run` 中保存:

| 字段 | 内容 |
|------|------|
| question / normalized_question | 原问题与指代消解后问题 |
| release_id | 语义模型版本 |
| plan_raw / plan_approved | 模型输出计划, 审批后计划 (含注入过滤) |
| evidence | 每个 span 链接到哪个对象、通过什么途径 |
| sql / sql_params / datasource_id | 最终执行 SQL 与参数 |
| row_count / truncated / duration_ms (各阶段) | 执行统计 |
| answer_text / chart_spec | 最终答案 |
| doc_answer | 按资料回答时的回答与出处 (`{mode, text, sources}`), 或拒答时附上的相关资料 (`{mode: related, sources}`), 见 §11 |
| llm_calls | 每次模型调用的模型名、tokens、耗时 (不存完整 prompt, 存 prompt 模板版本 + 上下文包 hash) |
| status | `succeeded / clarified / rejected / failed` |

前端答案卡片的"口径与来源"抽屉直接渲染该 trace; 任何人拿到 `run_id` (有权限时) 都可以复现: 同一 Release + 同一 Approved Plan + 同一 `as_of` → 同一 SQL。

## 10. 性能目标 (MVP)

| 阶段 | P50 | P95 |
|------|-----|-----|
| 规划 (含 1 次 LLM) | 2.5 s | 6 s |
| 审批 + 编译 + 检查 | 50 ms | 200 ms |
| 数据库执行 | 取决于数据源, 超时 30 s | |
| 首个答案 token | 4 s | 9 s |

缓存: 相同 `plan_hash` + `as_of` + 数据源"数据新鲜度戳"命中时直接返回结果 (TTL 10 分钟, 可按数据源配置)。

## 11. 知识库检索与按资料回答 (2026-09, 01 §7, ADR-019)

### 11.1 流程

```
Core ask!                                   AI Plane
 ├─ 可见文档 id (角色) ─ POST /kb/search ──> 混合检索 (与规划并行, 15–50 ms)  → {hits, kind}
 ├─ POST /plan ────────────────────────────> 规划 (照常)
 ├─ ① 校验计划 (照常)
 ├─ ② kb/route(计划, 检索结果, 计划里指标的口径说明) → 照常 | 按资料回答 | 拒答附相关资料
 │     └─ 按资料回答: stage "reading" ─ POST /kb/answer ─> 只依据片段作答 [n] (DeepSeek 约 1–1.3 s)
 │           found → answer {text, doc{mode, text, sources}} · run 成功, intent = doc_answer · 审计 kb.answer
 │           not found → 回到照常处理 (拒答时附相关资料)
 └─ ③ 审批/执行/叙述 (照常)
```

- 检索在规划的同时进行, 数据问题的总耗时不变 (实测 “今年华东大区的销售收入” 71 ms, 检索 18 ms)。用户没有可见资料时只做问法判断。
- 检索失败、AI Plane 不支持知识库接口时静默跳过, 不影响问数。改口径重跑、选择澄清选项时不检索。

### 11.2 检索打分

片段来自 `kb_chunk`, AI Plane 按文档加载到内存 (向量按 “模型 + 文本哈希” 缓存在 `vec_embedding`, 重启或重新解析只算新增文本):

`score = 0.6 × 向量余弦 (bge-small-zh) + 0.4 × 关键词加权覆盖率`

- 关键词: 问题按虚词与疑问词 (“的/是/怎么/多少/请问…”) 切段, 段内取相邻两字; 覆盖率 = 命中关键词的 idf 之和 ÷ 全部关键词的 idf 之和。
  不用分词词典, 行业词 (“回款率”“账期”) 不会漏。
- 相关 (relevant): `score ≥ 0.50`, 或向量余弦 ≥ 0.68 (换了说法), 且关键词覆盖率 ≥ 0.15 (一个关键词都对不上的不算, 避免 “看起来像” 的误召回)。
  很相关 (strong): `score ≥ 0.65`, 没有大模型时才直接摘录。没有向量模型时只用关键词覆盖率 (相关 ≥ 0.5, 很相关 ≥ 0.7)。
- 阈值用 Demo 资料校准 (`tests/test_kb.py`: 10 个应命中、9 个无关问题), 换行业资料后建议用检索测试 (06 §3.10) 复核。

### 11.3 问法判断与路由

问法 (`askdata.kb.text.question_kind`):
- **knowledge**: 明确的知识类问法 —— 是什么/什么意思/定义/怎么算/计算公式/…的口径/有什么规定/标准是多少/流程/怎么办理/注意事项。
- **data**: 明显要数据 —— 时间范围 (今年/上月/2026 年/近 3 个月)、排名/最高/趋势/同比/占比、按…分组、明细/清单。
- **maybe**: 其他 (含只有 “多少” 的问法: “A 级客户的折扣上限是多少” 问的是规则)。
- 验收集与泛化集的全部问题都不会被判为 knowledge (单元测试保证), 数据问题的结果不受知识库影响。

| 规划结果 | 问法 | 有相关片段 | 处理 |
|----------|------|-----------|------|
| 任意 | knowledge | 有, 或计划里的指标有口径说明 | 按资料回答 (口径说明作为资料, 出处 “语义模型”) |
| 拒答 (未定义指标 / 超出范围), 澄清 (找不到指标 / 把握不大) | knowledge / maybe | 有 | 按资料回答 |
| 拒答 (未定义指标 / 超出范围) | data (或资料回答不了) | 有 | 照常拒答, 卡片附 “资料中的相关内容” (最多 3 条) |
| 查数 / 其他澄清 (歧义词、缺少取值) / 越权拒答 | data / maybe | — | 照常 |

### 11.4 回答的约束

- 大模型只看到编号的资料片段 (最多 5 条 + 口径说明), 要求: 只用资料里的内容, 每句标 [n], 资料不足以回答时 `found=false`
  (“资料只有回款率的定义, 没有今年的数值”)。
- 校验 (不通过时改用摘录): 引用编号必须在资料范围内且至少有一个; 回答中的数字 (1–10 的序号除外) 必须在资料原文里出现。
- 摘录模式 (没有大模型、模型失败或校验不通过): 在第一个很相关的片段中取与问题关键词最匹配的 1–2 句原文, 标出处。
- 答案卡片标明 “依据资料回答 · 不是数据查询结果”, 出处可展开原文; 不显示 SQL。追溯抽屉列出全部候选资料并标出被引用的。

