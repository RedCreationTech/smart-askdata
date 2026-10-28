# 智治引擎补齐项闭环验收

> 验收日期：2026-10-28（Asia/Shanghai）  
> 验收分支：`feat/zhizhi-dm-jvm`（worktree `wt-dm`）  
> 原则：不以“页面存在”判定完成，必须同时具备实现、权限/失败边界、真实数据执行和可重复证据。

## 结论

本轮识别出的“不完善、不闭环、未实现”项均已补齐到可验收状态。重点不是增加静态入口，而是把动态本体、全量画像、联邦权限、质量治理编排、发布 API 和五类数据库真实执行串成闭环。

## 需求闭环矩阵

| 能力 | 本轮实现 | 关键边界 | 真实验收 | 状态 |
|---|---|---|---|---|
| 联邦查询权限下推 | 将语义行/列策略映射到物理数据源、schema、表和列；查询前改写物理表 | 业务用户无编辑器试算权限；策略无法映射或字段不存在时 fail closed；已保存视图与已发布 API 都在执行时重新取策略 | 张伟查询逻辑视图仅返回 `华东大区`；策略未覆盖的 `sales_order` 查询返回 `federation.policy_unresolved` | 已闭环 |
| 动态业务本体 | 新增实体、实体关系、动作三类可版本化对象；候选发现、来源证据、置信度、覆盖率、演进计划和工作区草稿 | 本体对象进入现有“草稿 → 发布 → 回滚”流程，不绕过版本治理 | 18 个实体、13 条关系；数据集/维度覆盖率 100%；浏览器创建动作草稿并展示三种对象类型 | 已闭环 |
| 全量数据画像 | AI Plane 新增全表画像；Core 提供表画像接口；数据源详情增加独立“全量数据画像”页签 | 与 200 行样例严格区分；返回真实总行数、空值、唯一性、数值统计和分类 Top 值 | `sales_order` 真实扫描 14,646 行、6 列，页面明确标注“不是 200 行抽样估算” | 已闭环 |
| 低代码质量治理 | 编排新增质量规则、字段转换、去重节点；补充编译、校验、配置面板和 15 节点多表样例 | DAG、字段、表达式、参数和数据源权限全部后端校验；发布快照不受后续草稿修改影响 | 真浏览器完成质量 → 转换 → 去重 → 多表关联 → 聚合试算；编译 SQL 含派生字段与窗口去重 | 已闭环 |
| 数据 API 发布 | 编排可保存、试算、发布为只读 API，并生成在线文档和 OpenAPI | Bearer 令牌仅明文返回一次；无令牌拒绝；轮换后旧令牌立即失效；发布者不存在时拒绝执行 | 13/13 自动验收：发布、调用、拒绝、轮换、文档、OpenAPI 全通过 | 已闭环 |
| 五类数据库智能建表 | PostgreSQL、MySQL、KingbaseES、达梦、Neo4j 的 DDL 编译与执行适配；达梦走 Core JDBC 代理 | DDL 白名单、确认开关、只读/危险语句拒绝；密码保留在 Core；测试脚本独立清理 | 五个真实容器目标 5/5 通过；达梦浏览器流程 24/24 通过 | 已闭环 |
| 跨源向导 | 表/字段目录、连接配置、过滤、聚合、SQL 生成、预览、保存视图 | 数据源授权、只读 SQL、超时/行数限制、发布前校验 | PostgreSQL Attach + 达梦物化真实预览 34 行；浏览器验收 34/34 | 已闭环 |
| 图关系挖掘 | 路径去重、邻居/最短路径/社区发现；自定义 Cypher 只读校验；挖掘结果一键回写为动态本体草稿（5-C1，带来源/规则/置信度/本次挖掘参数） | 写入型 Cypher 拒绝；回写只按 mode 在服务端重跑只读挖掘、不接受前端下发的节点边；已存在对象跳过不覆盖；结果落 `draft` 仍需校验发布 | 单元测试覆盖路径去重、写操作拒绝和 Louvain 社区；真浏览器 10/10 见 [指标5 验收记录](indicator5-graph-ontology.md) | 已闭环 |
| 多模态解析与入库 | 保留既有识别、代码生成、沙箱执行、结构化预览和入库链路，并纳入本轮回归 | 沙箱超时/资源限制；入库结构校验；不直接执行模型自由生成的危险代码 | AI Plane 全量测试与现有指标 2 验收说明通过 | 已闭环 |

## 可重复证据

### 浏览器证据

- [补齐项浏览器验收 JSON](evidence/closure/closure-browser.json)：16/16。
- [动态业务本体](evidence/closure/screenshots/01-ontology.png)
- [全量数据画像](evidence/closure/screenshots/02-full-profile.png)
- [质量治理编排](evidence/closure/screenshots/03-pipeline-quality-chain.png)
- [编排真实试算](evidence/closure/screenshots/04-pipeline-preview.png)
- [智能建表浏览器验收](evidence/indicator3/ddl-browser.json)：24/24。
- [跨源向导浏览器验收](evidence/indicator4/guide-browser.json)：34/34。
- [图挖掘 → 本体回写浏览器验收](evidence/indicator5/graph_ontology_writeback.json)：10/10，
  记录见 [指标5 加分项 5-C1 验收记录](indicator5-graph-ontology.md)。

### 接口与数据证据

- [策略下推验收](evidence/closure/policy-enforcement.json)：6/6。
- [质量编排与开放 API 验收](evidence/closure/pipeline-api.json)：13/13。
- [达梦数据源验收](evidence/indicator1/dameng.json)。

可重复执行：

```bash
python3 tools/e2e_policy_federation.py --base http://127.0.0.1:3110
python3 tools/e2e_pipeline_api.py --base http://127.0.0.1:3110
node tools/e2e_closure_browser.cjs --base http://127.0.0.1:3110
node tools/e2e_ddl_browser.cjs --base http://127.0.0.1:3110
node tools/e2e_guide_browser.cjs --base http://127.0.0.1:3110
# 5-C1 图挖掘 → 本体回写在主工作区环境复跑（tools/local/up.sh 起的 Core :3000）
services/ai/.venv/bin/python tools/e2e_graph_ontology_writeback.py --reset --base http://localhost:3000
```

## 回归结果

| 测试层 | 结果 |
|---|---:|
| AI Plane 全量测试 | 249 passed，60 skipped（跳过项为默认关闭的外部集成） |
| Core 全量测试 | 82 tests，496 assertions，0 failures（含 5-C1 图挖掘回写 5 个新测试） |
| 前端单元测试 | 25 tests，121 assertions，0 failures |
| 五类数据库真实 DDL | 5 passed |
| 补齐项真浏览器 | 16/16 |
| 达梦智能建表真浏览器 | 24/24 |
| 跨源向导真浏览器 | 34/34 |
| 联邦策略闭环 | 6/6 |
| 编排/API 闭环 | 13/13 |
| 图挖掘 → 本体回写真浏览器（5-C1） | 10/10 |

前端编译仍有 4 条来自既有管理页 Day.js 动态调用的类型推断警告，不影响编译、运行和本轮功能；本轮新增页面与代码无编译错误。

## “出彩”点

1. **权限不只停在问数层。** 任意联邦 SQL、已保存逻辑视图和已发布数据 API 都在真实执行前下推物理策略；不能证明安全时直接拒绝，而不是静默放行。
2. **本体不是静态大屏。** 实体、关系、动作均是有来源、有置信度、有覆盖率、可草稿/发布/回滚的治理对象，可由数据源变化生成演进计划，也可由一次真实的图挖掘发现回写草稿。
3. **画像不是样例统计。** 页面同时保留快速样例与全表画像，明确统计口径，避免用 200 行样本冒充全量质量结论。
4. **编排不是画图。** 质量校验、转换、去重、多表关联、聚合一直执行到开放 API，令牌轮换、权限重算和在线契约也完整可验。
5. **国产数据库不是纸面兼容。** 金仓、达梦与 PostgreSQL/MySQL/Neo4j 一起跑真实建表；达梦凭据封装在 Core JDBC 代理中，AI Plane 不接触数据库密码。

## 验收口径说明

- “已闭环”表示代码、异常边界和真实执行证据均具备，不表示工作区草稿自动发布；本体与语义对象仍须按治理流程人工审核后发布。
- 自动生成的本体候选保留来源与置信度，避免把算法建议伪装为业务事实。
- 所有证据文件均不保存完整 API 令牌或数据库口令。
