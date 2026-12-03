# 智治引擎补齐项闭环验收

> **历史记录，不作为当前整体验收结论。** 本文保留 2026-10-28 的实现和测试描述；部分“已闭环”、性能和跳过项口径后来发现需要补充核验，MySQL 环境也已调整。当前结果、逐条证据及未完成项以 [现场实测准备记录（2026-11-16）](field-readiness-20261116.md) 为准。

> 验收日期：2026-10-28（Asia/Shanghai）  
> 验收分支：`feat/zhizhi-dm-jvm`（worktree `wt-dm`）  
> 原则：不以“页面存在”判定完成，必须同时具备实现、权限/失败边界、真实数据执行和可重复证据。

## 结论

本轮识别出的“不完善、不闭环、未实现”项已补齐到可验收状态。重点不是增加静态入口，而是把动态本体、全量画像、联邦权限、质量治理编排、发布 API、图挖掘、万行级跨源性能和五类数据库真实执行串成闭环。

## 需求闭环矩阵

| 能力 | 本轮实现 | 关键边界 | 真实验收 | 状态 |
|---|---|---|---|---|
| 联邦查询权限下推 | 将语义行/列策略映射到物理数据源、schema、表和列；查询前改写物理表 | 业务用户无编辑器试算权限；策略无法映射或字段不存在时 fail closed；已保存视图与已发布 API 都在执行时重新取策略 | 张伟查询逻辑视图仅返回 `华东大区`；策略未覆盖的 `sales_order` 查询返回 `federation.policy_unresolved` | 已闭环 |
| 动态业务本体 | 新增实体、实体关系、动作三类可版本化对象；候选发现、来源证据、置信度、覆盖率、演进计划和工作区草稿 | 本体对象进入现有“草稿 → 发布 → 回滚”流程，不绕过版本治理 | 25 个实体、23 条关系（含图挖掘回写草稿）；数据集 25/25、维度 85/85 覆盖 100%；浏览器创建动作草稿并展示三种对象类型 | 已闭环 |
| 全量数据画像 | AI Plane 新增全表画像；Core 提供表画像接口；数据源详情增加独立“全量数据画像”页签 | 与 200 行样例严格区分；返回真实总行数、空值、唯一性、数值统计和分类 Top 值 | `sales_order` 真实扫描 14,646 行、6 列，页面明确标注“不是 200 行抽样估算” | 已闭环 |
| 低代码质量治理 | 编排新增质量规则、字段转换、去重节点；补充编译、校验、配置面板和 15 节点多表样例 | DAG、字段、表达式、参数和数据源权限全部后端校验；发布快照不受后续草稿修改影响 | 真浏览器完成质量 → 转换 → 去重 → 多表关联 → 聚合试算；编译 SQL 含派生字段与窗口去重 | 已闭环 |
| 数据 API 发布 | 编排可保存、试算、发布为只读 API，并生成在线文档和 OpenAPI | Bearer 令牌仅明文返回一次；无令牌拒绝；轮换后旧令牌立即失效；发布者不存在时拒绝执行 | 13/13 自动验收：发布、调用、拒绝、轮换、文档、OpenAPI 全通过 | 已闭环 |
| 五类数据库智能建表 | PostgreSQL、MySQL、KingbaseES、达梦、Neo4j 的 DDL 编译与执行适配；达梦走 Core JDBC 代理；支持自然语言描述生成 DDL | DDL 白名单、确认开关、只读/危险语句拒绝；密码保留在 Core；测试脚本独立清理 | 五个真实容器目标 5/5 通过；达梦浏览器流程 30/30 通过；自然语言建表 5 方言 × 3 描述 15/15（`deepseek-chat`，均 `attempts=1`） | 已闭环 |
| 跨源向导 | 表/字段目录、连接配置、过滤、聚合、SQL 生成、预览、保存视图；Neo4j 节点标签与关系类型作为只读投影源参与同一视图 | 数据源授权、只读 SQL、超时/行数限制、发布前校验；图源只读，写图一律拒绝 | 20/20 接口检查覆盖 7 类跨源用例（JOIN 300 / 聚合 16 / UNION 40 / 三源子查询 9 / LEFT JOIN 聚合 24 / 向导生成视图 133 / 达梦三方言 63 行），逐行与三路驱动直连基线一致；三源图×表视图 174 行对基线 174 行；浏览器验收 34/34 | 已闭环 |
| 4-C1 万行级跨源性能 | 独立基准表（`tools/seed_perf_volume.py`，固定种子、幂等）：erp `sales_order` 14,646 + qms `bench_field_feedback` 20,000 + mes `bench_qc_inspection` 60,000，三源关联后聚合 | 基准表与业务表同库同只读账号；业务演示表行数原样保留、不混写；结果必须对驱动直连基线 | 三源关联 632,300 行，20 轮 P95 413.9 ms（≤5 s）；关联行数/反馈量/不合格数/订单数与逐批次 PG+MySQL 直连基线逐项相等 | 已闭环 |
| 图关系挖掘 | 两跳邻居、最短路径、全图 Louvain 社区、路径去重与自定义只读 Cypher；交互画布支持拖拽/缩放/点击属性，社区着色并统计成员；挖掘结果回写本体草稿 | 写入型 Cypher 拒绝；遍历深度封顶 1–10 跳、结果行数受限；采样时明确标注子图，不冒充全图；回写只写语义工作区草稿，不写图数据 | 26/26 接口 + 17/17 真浏览器：两跳集合与 Neo4j 完全一致；4 跳路径与官方 `shortestPath` 跳数及 elementId 序列逐节点相同；629 节点/1683 关系全图 Louvain 得 15 社区、模块度 0.4076、129–230 ms；15 社区 15 色，单击节点显示 8 条属性，拖拽 139 px，滚轮缩放 1.334×；回写 17 个对象均带 `graph_mining` 来源与样例边 | 已闭环 |
| 多模态解析与入库 | 既有识别、代码生成、沙箱执行、结构化预览和入库链路纳入回归；新增 YAML、XML 确定性解析（加分项） | 沙箱超时/资源限制；入库结构校验；含 `<!DOCTYPE`/`<!ENTITY` 的 XML 既不认领也不进解析器；定宽报表仍走大模型生成解析代码（2-C1 未被新规则抢占） | AI Plane 279 passed/60 skipped；YAML 5 例 + XML 4 例 + 3 条边界 12/12 逐格比对；37 例全量复跑：自由文本 90.9%（≥85%）、报告 100%，线上自动修复实测 `attempts=2, fixed=True`，定宽报表 LLM 生成代码 1 次通过；浏览器识别置信度与预览一致，DTD 样本在页面上也不执行 | 已闭环 |
| 全量解析落库与导出 | 页面只展示有限预览；落库与 CSV/JSON 导出由后端对原始文本/文件重新执行已确认解析器，不再把预览行当全量数据 | 输入被截断或达到 50,000 行上限时拒绝落库/导出；生成代码仍在沙箱内执行 | 1,505 行落库回归与 1,205 行导出回归均逐行通过，证明没有 1,000 行预览截断 | 已闭环 |
| 写后治理闭环 | 智能建表和解析落库成功后自动重扫元数据，并对目标表执行全量画像 | 主写入成功但画像失败时返回结构化告警，不把已完成写入伪装为失败 | 五方言真实建表均完成“执行 → 元数据回读”；返回中包含 `governance.scan/profile` | 已闭环 |
| 本体动作可执行 | `action` 可绑定已保存低代码编排并在本体页一键执行；结构变化扫描后自动生成演进提案并进入工作区复核 | 每次执行重新校验编排、数据源授权、行列策略并写审计；未绑定编排明确拒绝 | `action.sales_category_summary` 绑定编排后真实返回 ERP 4 行结果 | 已闭环 |
| 逻辑视图一键发布 API | 已保存逻辑视图可冻结为 `logical_view` 编排节点并直接发布只读 REST API | Bearer 令牌、策略重算、审计、限行、超时、在线文档和 OpenAPI 全部复用发布链路 | `trace_graph_quality` 发布后 Bearer 调用三源视图返回 9 行，在线文档包含该路径 | 已闭环 |
| 编排定时调度 | 编排可设置 5 分钟–7 天间隔、参数、启停；数据库认领避免多实例重复，进程中断 30 分钟后可接管 | 调度创建人失效、权限变化、策略变化均 fail closed；保存每次状态、错误、行数和累计次数 | 强制到期后后台认领并执行成功，记录 `succeeded / 4 rows / run_count=1`，随后清理测试调度 | 已闭环 |

## 可重复证据

### 浏览器证据

- [补齐项浏览器验收 JSON](evidence/closure/closure-browser.json)：16/16。
- [动态业务本体](evidence/closure/screenshots/01-ontology.png)
- [全量数据画像](evidence/closure/screenshots/02-full-profile.png)
- [质量治理编排](evidence/closure/screenshots/03-pipeline-quality-chain.png)
- [编排真实试算](evidence/closure/screenshots/04-pipeline-preview.png)
- [智能建表浏览器验收](evidence/indicator3/ddl-browser.json)：30/30。
- [跨源向导浏览器验收](evidence/indicator4/guide-browser.json)：34/34。
- [图关系挖掘浏览器验收](evidence/closure/graphmine-browser.json)：17/17，附 4 张截图。
  - [社区着色与图例](evidence/closure/screenshots/01-graphmine-communities.png)
  - [点击节点显示属性](evidence/closure/screenshots/02-graphmine-node-selected.png)
  - [拖拽节点](evidence/closure/screenshots/03-graphmine-node-dragged.png)
  - [滚轮缩放](evidence/closure/screenshots/04-graphmine-zoomed.png)
- [跨源向导图×表走查](evidence/closure/federation-graph.json) 内的 `browser_walkthrough`：三源（Neo4j+PostgreSQL+MySQL）逐步点击并读回 DOM 与 app-db。
- [图挖掘 → 本体回写浏览器验收](evidence/indicator5/graph_ontology_writeback.json)：10/10，
  记录见 [指标5 加分项 5-C1 验收记录](indicator5-graph-ontology.md)。

### 接口与数据证据

- [策略下推验收](evidence/closure/policy-enforcement.json)：6/6。
- [质量编排与开放 API 验收](evidence/closure/pipeline-api.json)：13/13。
- [跨源图×表闭环](evidence/closure/federation-graph.json)：20/20 项检查 + 7 类用例 + 浏览器走查。
- [4-C1 延迟与基线实测](evidence/closure/federation-perf.json)：万行级基准 P95 413.9 ms，业务表与图源用例最差 P95 586.8 ms，结果对驱动基线逐项相等。
- [图关系挖掘接口闭环](evidence/closure/graphmine-mining.json)：26/26。
- [YAML/XML 解析加分项](evidence/closure/parse-formats.json)：12/12。
- [达梦数据源验收](evidence/indicator1/dameng.json)。

各指标的逐条对照见 [指标 1](indicator1-sources.md)、[指标 2](indicator2-parse.md)、[指标 3](indicator3-ddl.md)、[指标 4](indicator4-federation.md)、[指标 5](indicator5-graphmine.md)。

可重复执行（`services/ai/.venv` 里才有 neo4j / psycopg2 / pymysql 驱动，驱动直连基准必须用它）：

```bash
PPY=services/ai/.venv/bin/python
$PPY tools/seed_perf_volume.py
$PPY tools/e2e_federation_graph.py --base http://127.0.0.1:3110
$PPY tools/e2e_federation_perf.py  --base http://127.0.0.1:3110 --runs 20
$PPY tools/e2e_graphmine_flow.py   --base http://127.0.0.1:3110
python3 tools/e2e_parse_formats.py --base http://127.0.0.1:3110
python3 tools/e2e_policy_federation.py --base http://127.0.0.1:3110
python3 tools/e2e_pipeline_api.py --base http://127.0.0.1:3110
node tools/e2e_closure_browser.cjs --base http://127.0.0.1:3110
node tools/e2e_ddl_browser.cjs --base http://127.0.0.1:3110
node tools/e2e_guide_browser.cjs --base http://127.0.0.1:3110
PLAYWRIGHT_DIR=/Users/mahaiqiang/git/mine/chuangke_admin/node_modules \
  node tools/e2e_graphmine_browser.cjs --base http://localhost:3110
# 5-C1 图挖掘 → 本体回写在主工作区环境复跑（tools/local/up.sh 起的 Core :3000）
services/ai/.venv/bin/python tools/e2e_graph_ontology_writeback.py --reset --base http://localhost:3000
```

## 回归结果

| 测试层 | 结果 |
|---|---:|
| AI Plane 全量测试 | 279 passed，60 skipped（跳过项为默认关闭的外部集成） |
| Core 全量测试 | 79 tests，470 assertions，0 failures |
| 前端单元测试 | 25 tests，121 assertions，0 failures |
| 五类数据库真实 DDL | 5 passed |
| 补齐项真浏览器 | 16/16 |
| 达梦智能建表真浏览器 | 30/30 |
| 跨源向导真浏览器 | 34/34 |
| 联邦策略闭环 | 6/6 |
| 编排/API 闭环 | 13/13 |
| 跨源图×表闭环 | 20/20 |
| 图关系挖掘接口闭环 | 26/26 |
| 图关系挖掘真浏览器 | 17/17 |
| YAML/XML 解析加分项 | 12/12 |
| 本机全量实库自检 | 9 passed，0 failed，0 skipped |
| 4-C1 万行级三源关联（5 用例 × 20 次） | P95 413.9 ms，≤ 5 s；基线逐项一致 |
| 图挖掘 → 本体回写真浏览器（5-C1） | 10/10 |

前端编译仍有 4 条来自既有管理页 Day.js 动态调用的类型推断警告，不影响编译、运行和本轮功能；本轮新增页面与代码无编译错误。

## “出彩”点

1. **权限不只停在问数层。** 任意联邦 SQL、已保存逻辑视图和已发布数据 API 都在真实执行前下推物理策略；不能证明安全时直接拒绝，而不是静默放行。
2. **本体不是静态大屏。** 实体、关系、动作均是有来源、有置信度、有覆盖率、可草稿/发布/回滚的治理对象，可由数据源变化生成演进计划，也可由一次真实的图挖掘发现回写草稿。
3. **画像不是样例统计。** 页面同时保留快速样例与全表画像，明确统计口径，避免用 200 行样本冒充全量质量结论。
4. **编排不是画图。** 质量校验、转换、去重、多表关联、聚合一直执行到开放 API，令牌轮换、权限重算和在线契约也完整可验。
5. **国产数据库不是纸面兼容。** 金仓、达梦与 PostgreSQL/MySQL/Neo4j 一起跑真实建表；达梦凭据封装在 Core JDBC 代理中，AI Plane 不接触数据库密码。
6. **图与表不是两套系统。** Neo4j 节点/关系以只读投影进入同一联邦视图，跨源 JOIN / 聚合 / UNION 的行数与直连三个库算出的基线逐行一致，不是各查各的再拼页面。
7. **结论可被第三方复核。** 两跳集合、最短路径、社区划分、跨源行数都拿 Neo4j / PostgreSQL / MySQL 驱动直连算基准，避免用平台自己的输出自证。

## 口径说明：4-C1 的万行级数据从哪来

- 4-C1 的“每源 ≥1 万行”由一组独立基准表满足：erp 用真实 `sales_order`（14,646 行），qms/mes 另建
  `bench_field_feedback`（20,000）与 `bench_qc_inspection`（60,000），业务键取自 erp 订单与 mes 批次，
  固定种子、幂等可重建（`tools/seed_perf_volume.py`）。
- 没有直接放大业务演示表：`qms.field_feedback`、`mes.qc_inspection` 同时被跨源向导（34 行）与
  逻辑视图（174 行）等证据引用，放大它们会改掉已验收的行数；基准表与业务表同库、同只读账号、同联邦通路，
  不改业务数据语义。
- 业务演示库的千行级行数原样保留在 `federation-perf.json → source_row_counts`，不把基准表说成业务数据；
  十万行级压测仍属未覆盖范围（见[指标 4 已知限制](indicator4-federation.md)）。

## 验收口径说明

- “已闭环”表示代码、异常边界和真实执行证据均具备，不表示工作区草稿自动发布；本体与语义对象仍须按治理流程人工审核后发布。
- 自动生成的本体候选保留来源与置信度，避免把算法建议伪装为业务事实。
- 所有证据文件均不保存完整 API 令牌或数据库口令。
