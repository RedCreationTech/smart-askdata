# 指标 5 加分项 5-C1 验收记录：图关系挖掘结果回写动态本体

- 验收日期：2026-10-28（Asia/Shanghai）
- 环境：本机 Docker（平台库 `askdata_dev` :55432 + 靶实例），Core `127.0.0.1:3000`，AI Plane `127.0.0.1:8100`，
  Neo4j 图谱数据源 `kg`（`bolt://127.0.0.1:57687`，5.26.32，629 节点 / 1683 关系）
- 账号：`lisi`（数据建模师，`model.edit`）、`zhangwei`（业务用户，只有 `ask`，用于反向验证）
- 代码版本：`feat/zhizhi-engine`
- 浏览器：Playwright + Chromium 1440×960（headless，`locale=zh-CN`），非人工截图

## 1. 这一项补的是什么缺口

M5 的图关系挖掘页此前只能「看」：邻居展开、最短路径、社区发现的结果停留在画布上，
挖出来的实体和关系进不了语义模型；动态业务本体的候选只从关系库 Schema 推导。
5-C1 把两端接起来：**一次真实的图挖掘发现 → 一批带来源、规则、置信度的本体草稿**，
并且仍然走「草稿 → 校验 → 发布 → 回滚」，不绕过治理。

## 2. 实现落点

| 位置 | 作用 |
|---|---|
| [semantic/ontology.clj:135](apps/core/src/clj/hongchuang/askdata/semantic/ontology.clj#L135) `graph-candidates` | 节点标签 → `entity.<slug>`（`definition.graph = {datasource, node_label}`）；边三元组 → `ontrel.<from>__<to>`，同一对实体有多个关系类型时降级为 `ontrel.<from>__<rel>__<to>` 避免互相覆盖 |
| [semantic/ontology.clj:188](apps/core/src/clj/hongchuang/askdata/semantic/ontology.clj#L188) `writeback-from-graph!` | 幂等落库：先按 ref 查已存在对象，只创建缺失的，已存在的计入 `:skipped`，**不 update 人工编辑过的定义** |
| [graphmine.clj:102](apps/core/src/clj/hongchuang/askdata/graphmine.clj#L102) `writeback-ontology!` | 只接收 `{datasource, mode, 挖掘参数}`，**在服务端重跑一次只读挖掘**再回写；不接受前端传来的节点/边，杜绝伪造来源进入治理模型；审计事件 `graph.writeback_ontology` |
| [web/routes/api.clj:358](apps/core/src/clj/hongchuang/askdata/web/routes/api.clj#L358) | `POST /api/v1/graphmine/ontology-draft`（`GraphWriteback` malli 契约，mode 只允许三个枚举值） |
| [controllers/graphmine.clj:35](apps/core/src/clj/hongchuang/askdata/web/controllers/graphmine.clj#L35) | `guarded deps req "model.edit"`：权限在后端下推，前端只决定按钮是否出现 |
| [views/graphmine.cljs:331](apps/core/src/cljs/hongchuang/askdata/views/graphmine.cljs#L331) `writeback-card` | 画布下方「登记为本体草稿」入口 + 结果提示 + 本次新增对象 ref 标签 + 「去动态业务本体校验并发布」跳转 |
| [views/ontology.cljs:194](apps/core/src/cljs/hongchuang/askdata/views/ontology.cljs#L194) | 本体列表新增「来源」列：`图挖掘发现 / Schema 推导 / 外键推导 / 语义关系 / 人工定义`，悬浮内容给出规则、数据源、Neo4j 标签、样本量、本次挖掘参数与置信度 |
| [semantic/workspace.clj:220](apps/core/src/clj/hongchuang/askdata/semantic/workspace.clj#L220) | 发布校验新增 `ontology.no_source`：实体既没有 `ds.*` 数据集，也没有 `graph.datasource + node_label` 时不允许发布 |

`EntitySchema` 的 `:datasets` 由必填改为可选，是为了让图来源的实体能进本体；
代价（关系库实体可能一个物理落点都没有）由上面的 `ontology.no_source` 规则补回，
所以「每个实体都能回答凭什么在这儿、落到哪儿」这条口径在发布门禁上仍然成立。

## 3. 真浏览器验收（10/10 通过）

证据：[graph_ontology_writeback.json](evidence/indicator5/graph_ontology_writeback.json)
截图：`01-graph-search` · `02-neighbors` · `03-writeback-first` · `04-writeback-idempotent` · `05-ontology-source-column`

| # | 检查 | 实测结果 |
|---|---|---|
| 1 | 图数据源与检索 | `lisi` 看到 `kg`，标签 `Batch` 命中 5 个节点，取 B001 做邻居展开（画布 11 节点 / 10 关系） |
| 2 | 界面首次回写 | 「已登记 7 个本体草稿 · 实体 4 / 关系 3 · 本次候选 7 项, 已存在跳过 0 项」；接口核对本体里确实新增这 7 个 ref |
| 3 | 界面重复点击幂等 | 第二次「已登记 0 个本体草稿 · 实体 0 / 关系 0 · 本次候选 7 项, 已存在跳过 7 项」 |
| 4 | 来源列可见 | 7 个对象的「来源」列都是 `图挖掘发现`，悬浮：`规则 node_label · 数据源 kg · Neo4j 标签 Batch · 样本 1 个节点 · 挖掘参数: neighbors, node=…, 本次 11 节点/10 边 · 置信度 0.8` |
| 5 | 落库为草稿 | 7 个对象 `status` 全部 `draft`、`revision` 1 —— 未发布，不影响问数与图谱 |
| 6 | 接口层幂等 | 同一发现再调 `POST /graphmine/ontology-draft`：`created: []`、`skipped` 7 项、`count: 0` |
| 7 | 来源可追溯 | `entity.batch` 的 `definition` 同时带 `graph.datasource/node_label` 与 `provenance.{mode,rule,datasource,node_count,samples,discovery,confidence}` |
| 8 | 关系基数保守登记 | `ontrel.batch__component`：`rel_type=MAKES`、`from/to` 指向本体实体、基数 `many_to_many`（无向邻接证明不了唯一性，宁可低报） |
| 9 | 权限下推 | `zhangwei`（只有 `ask`）调用回写 → HTTP 403 `auth.forbidden` |
| 10 | 只读边界 | `CREATE (…)` 走只读 Cypher 通道 → HTTP 422 `graph.cypher_readonly`；回写本身也不下发写语句 |

## 4. 自动化测试

| 层 | 结果 |
|---|---|
| Core 新增 `semantic/ontology_graph_test.clj` | 5 tests：标签→实体、边→关系、多关系类型不撞 ref、已存在只跳过不覆盖、`ontology.no_source` 门禁 |
| Core 全量 | 82 tests，496 assertions，0 failures（本轮新增的 5 个已含在内） |
| 前端编译 | `shadow-cljs compile app`：`0 warnings` |

## 5. 复现

```bash
# 1) 起环境（幂等，可重复运行）
export JAVA_HOME=/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home
tools/local/up.sh

# 2) 真浏览器验收（--reset 只清理本脚本自己产生的 graph_mining 草稿，让「首次创建」可重演）
services/ai/.venv/bin/python tools/e2e_graph_ontology_writeback.py --reset \
  --base http://localhost:3000 --shots docs/acceptance/evidence/indicator5

# 3) 后端单测
cd apps/core && TEST_JDBC_URL="jdbc:postgresql://localhost:55432/askdata_test?user=askdata&password=askdata&currentSchema=askdata,public" \
  clojure -M:test --focus hongchuang.askdata.semantic.ontology-graph-test
```

## 6. 已知限制（未计入完成项）

1. 回写只登记**标签级**的实体与关系类型级的关系，不推断属性；实体的 `identity/attributes` 仍需建模师在校验阶段补齐，否则发布时被 `ontology.no_source` 之外的维度覆盖检查挡住。
2. 置信度是规则级的固定值（实体 0.80 / 关系 0.72），不是统计估计；界面按「自动发现」而非「事实」呈现。
3. 社区发现模式回写的是该次结果里出现的标签与关系类型，社区编号本身不进本体（社区是分析视图，不是业务对象）。
4. 达梦连接器目前登记为 `dialect=postgres, queryable=True`，其真实问数执行链路尚未单独出证据，属于指标 1/4 的待办，不影响本项。
