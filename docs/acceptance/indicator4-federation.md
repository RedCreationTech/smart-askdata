# 指标 4 验收记录：多源数据逻辑整合

- 验收日期：2026-10-28（Asia/Shanghai）
- 环境：本机 Docker 靶实例（`askdata-local` 的 demo_erp/demo_mes/demo_qms/Neo4j，`zz-*` 的五方言测试实例）
  + Core `127.0.0.1:3110` + AI Plane `127.0.0.1:8110`
- 代码版本：`feat/zhizhi-dm-jvm`（worktree `wt-dm`）
- 口径：每个数字都来自脚本或真实浏览器实测，未实测的条件一律标注"未满足"，不用演示库规模冒充需求规模。

## 1. 数据源与真实行数

联邦目录里可同时选择下列数据源；行数是**驱动直连各源统计**的，不是平台估算值
（`tools/e2e_federation_perf.py` 每次运行都会重新量一遍）。

| 源 | 类型 | 关键表 | 真实行数 | 联邦取数方式 |
|---|---|---|---|---|
| `erp` | PostgreSQL | `sales_order` / `sales_order_line` | 14,646 / 27,111 | 直连下推 `attach` |
| `mes` | MySQL | `qc_inspection` / `production_batch` | 9,160 / 1,896 | 直连下推 `attach` |
| `qms` | PostgreSQL | `field_feedback` | 154 | 直连下推 `attach` |
| `trace` | Neo4j | 15 个图谱投影（8 节点标签 + 7 关系类型） | Batch 466 / Deviation 21 / edge_PRODUCED_OF 等 | 抽取物化 `materialize` |
| `eam` | PostgreSQL（达梦同款方言靶机之外的设备台账） | `alarm_event` / `maint_order` | 500 / 300 | 直连下推 `attach` |
| `wms` | MySQL | `outbound_line` / `inbound_line` | 1,200 / 1,000 | 直连下推 `attach` |
| `lims` | 达梦 DM8 | `lab_result` / `sample_receive` / `oos_record` | 1,200 / 600 / 150 ※ | 抽取物化 `materialize` |

※ 达梦没有 Python 侧驱动，这两个数字是**平台单源查询**（`SELECT count(*) FROM lims.SYSDBA.…`）读回的，
其余各源都是驱动直连统计。

4-C1 需要"每源 ≥1 万行"，而业务演示库只有 `erp` 达到万行级。为了不放大业务表（会改掉向导 34 行、
逻辑视图 174 行等既有证据的行数），另建了一组**独立基准表**（`tools/seed_perf_volume.py`，固定随机种子、幂等）：

| 源 | 基准表 | 行数 | 说明 |
|---|---|---:|---|
| `erp` | `sales_order` | 14,646 | 直接用真实业务表，不另造 |
| `qms` | `bench_field_feedback` | 20,000 | `order_no`/`batch_no` 取自 erp 订单与 mes 批次真实主键 |
| `mes` | `bench_qc_inspection` | 60,000 | `batch_no` 取自 `mes.production_batch` |

基准表与业务表同库、同只读账号、同联邦通路，已重新扫描进入向导目录；业务演示库的千行级行数仍在
`federation-perf.json → source_row_counts` 里原样保留，不混写。

`trace`、`eam`、`wms` 由 `demo/generate_sources.py` 一次生成，**共用同一批主数据与业务键**
（`batch_no` / `equip_code` / `supplier_code` / `material_code`），所以图×表的跨源 JOIN 用的是真实可对
的业务键，不是凑出来的样例。

## 2. 验收项逐条对照

| 编号 | 要求 | 结果 | 证据 |
|---|---|---|---|
| 4-A1 | ≥3 种异构源构建统一逻辑视图 | **通过**：三组 —— ① `trace`(Neo4j) + `eam`(PG) + `wms`(MySQL) 逻辑视图 `trace_graph_quality`、`trace_eam_wms_alarm_out`；② `erp`(PG) + `qms`(PG) + `lims`(**达梦**) 向导视图（34/34 真浏览器）；③ `erp`(PG) + `mes`(MySQL) + `qms`(PG) 三源关联 —— 需求建议的"MySQL + PostgreSQL + 达梦"另有专门用例（见 §2 用例 7） | `federation-graph.json → datasource.registered / catalog.dameng_available / view`、`indicator4/guide-browser.json` |
| 4-A2 | ≥5 个跨源用例（JOIN、UNION、过滤、聚合）与各源人工核算**完全一致** | **通过**：7 个用例逐行全等（含 1 个向导生成并带过滤参数的） | `federation-graph.json → cases + 7 项 check` |
| 4-A3 | 单一入口跨源查询 | **通过**：一个端点 `POST /api/v1/federation/views/:id/query`；页面「联邦视图」同样只选视图+填参数 | `view.query_through_single_endpoint`、`browser.views_unified_entrypoint` |
| 4-A4 | 视图定义全程低代码 | **通过**：「跨源向导」5 步（选源→选表/字段→连线→过滤→生成 SQL），页面断言无手写 SQL 输入框，生成 SQL 只读展示；34/34 | `indicator4/guide-browser.json`、截图 `indicator4/screenshots/01-07` |
| 4-B1 | 视图持久化可复用，源库变更后重查即反映 | **通过**：视图保存后重复执行结果稳定；向 `eam.alarm_event` 插一行同批次报警 → 视图中该批次 `alarms` 由 1 变 2；删掉探针行 → 结果与基线逐行相同 | `freshness.view_reflects_new_rows`、`freshness.probe_removed_and_view_back_to_baseline` |
| 4-B2（S） | Neo4j 图数据与关系表同一逻辑视图联合查询 | **通过**：图谱投影（`materialize`）与 PG/MySQL 表（`attach`）在同一 SQL/同一视图里 JOIN、聚合、UNION；页面标注每源取数方式 | `federation-graph.json` 全部 18 项检查 + `browser_walkthrough` |
| 4-C1（S） | 3 源、每源 ≥1 万行关联查询 P95 ≤5s | **通过**：基准表 14,646 / 20,000 / 60,000 行三源关联，P95 413.9 ms（20 轮），聚合结果与驱动直连基线逐项相等 | `closure/federation-perf.json → bench_3_source_10k_join / verdict` |

### 4-A2 的六个用例与基准算法

每个用例先用数据库驱动**直连各源**独立算出期望结果（Neo4j 用 Cypher、PG 用 psycopg2、MySQL 用 pymysql，
在 Python 里做等价 JOIN/聚合），再与平台统一接口返回的行逐行逐列比对，要求完全相等：

| 用例 | 形态 | 结果 | 逐行核对 |
|---|---|---|---|
| 图谱设备 × PG 维保工单 | 跨源 JOIN | 300 行 | `got1 == expect1`，基线 300 行 |
| 图谱供货关系（Supplier→Material）× MySQL 入库明细 | 跨源 JOIN + GROUP BY/SUM | 16 个供应商 | 聚合值逐项相等 |
| 图谱投影设备清单 ∪ PG 台账设备清单 | UNION ALL | 40 行 | 顺序、来源标签全等，且 `graph_only`/`ledger_only` 均为空集 |
| 图谱偏差链路 × PG 报警计数 × MySQL 领料计数 | 三源 + 两侧子查询 | 9 行 | `got4 == expect4` |
| 图谱批次→产品 × PG 报警 | LEFT JOIN + 聚合 | 24 个产品 | `got5 == expect5` |
| 跨源向导生成（图谱 Batch × PG 报警，`alarm_level >= $f0`，`$f0=3`） | 低代码 + 参数过滤 | 133 行 | 与 `alarm_event WHERE alarm_level>=3` 直连基线一致 |
| 达梦 OOS × PG 报警计数 × MySQL 领料计数 | 三方言 JOIN（达梦抽取物化 + PG/MySQL 直连下推） | 63 行 | PG/MySQL 侧 psycopg2/pymysql 直连计数，达梦侧单源投影取数后本地等价 JOIN，逐行全等（354 ms，`truncated=false`） |

页面复跑 ①：在「跨源向导」里选 `trace + eam + wms` 三源、连两条线、加一个报警等级过滤，生成的视图
`trace_eam_wms_alarm_out` 预览 **174 行**，与用 Neo4j + PG + MySQL 三个驱动手工拼出的基线 **174 行**一致
（`browser.guide_three_source_graph_join`）。

页面复跑 ②（需求建议的"MySQL + PostgreSQL + 达梦"方言组合）：`tools/e2e_guide_browser.cjs` 真浏览器
34/34（2026-10-28 14:38 重跑，截图 `indicator4/screenshots/01-07`）—— 选源步骤实际勾选
`erp·PostgreSQL`、`qms·PostgreSQL`、`lims·达梦 DM8`，向导生成的 SQL 三表 JOIN，预览 **34 行 / 588 ms**，
面板如实标注 `erp · 直连下推`、`qms · 直连下推`、`lims · 抽取物化 600 行`，保存视图后在联邦视图列表可见并可执行，
清理时删除临时视图。

## 3. 4-C1 延迟实测

`tools/e2e_federation_perf.py`：每个用例连续跑 20 次，取线性插值 P50/P95，含 HTTP 往返。

| 用例 | 参与源 | 结果规模 | P50 | P95 | 最大 |
|---|---|---|---|---|---|
| **4-C1 基准：`erp.sales_order × qms.bench_field_feedback × mes.bench_qc_inspection`** | erp+qms+mes（每源 ≥1 万行，均直连下推） | 关联 632,300 行、反馈 20,000 条、订单 10,913 个 | 361.0 ms | **413.9 ms** | 430.3 ms |
| `erp.sales_order × sales_order_line × qms.field_feedback × mes.qc_inspection` | erp+mes+qms（均直连下推，业务演示表） | 命中 1,215 组，汇总金额 5,182,330.13 | 282.6 ms | 296.9 ms | 297.4 ms |
| 逻辑视图 `trace_eam_wms_alarm_out`（带参数） | trace+eam+wms | 174 行 | 397.2 ms | 421.2 ms | 460.8 ms |
| 逻辑视图 `trace_graph_quality` | trace+eam+wms | 9 行 | 421.9 ms | 507.4 ms | 586.8 ms |
| `trace.graph.Batch × eam.alarm_event` 计数 | trace+eam | 400 报警 / 379 批次 | 275.4 ms | 298.1 ms | 302.6 ms |

- “每源 ≥1 万行”：**满足**。参与表 14,646 / 20,000 / 60,000 行，`verdict.each_source_ge_10k_rows=true`。
- 延迟条件（P95 ≤ 5 s）：**满足**，最差一组 P95 586.8 ms。
- 结果正确性：基准用例的关联行数、反馈数量、不合格检验数、去重订单数
  （632,300 / 6,607,839 / 49,521 / 10,913）与逐批次直连 PG+MySQL 的基线逐项相等，
  `verdict.bench_result_matches_driver_baseline=true`；不是只报一个好看的耗时。

基准数据可重复生成（幂等，行数已达标会跳过）：

```bash
services/ai/.venv/bin/python tools/seed_perf_volume.py
# 首次生成后重新扫描 erp(1)/mes(2)/qms(3)，让基准表进入向导目录（需登录态）
# POST /api/v1/datasources/{id}/introspect?wait=true
```


## 4. 权限与失败边界（跨源执行时同样生效）

- 行/列策略在执行前下推到物理源与物理表：业务账号 `张伟` 查逻辑视图只返回 `华东大区`；
  策略覆盖不到的 `sales_order` 直接返回 `federation.policy_unresolved`（fail closed，不静默放行）。
  证据：`closure/policy-enforcement.json` 6/6。
- 只读约束：联邦入口只接受 SELECT；预览有行数上限与超时（视图默认 `max_rows` 1000、`timeout_ms` 60000）。
- 图谱侧失败路径：查询不存在的节点标签返回 422 `federation.table_missing`，并提示"或所选账号无权访问"。
- 过滤条件一律编译成命名参数（`$f0`），不拼进 SQL 文本；`tools/e2e_guide_browser.cjs` 的
  `page.no_handwrite_sql` / `step5.sql_readonly_only` / `step5.sql_param` 三项断言守护这一点。

## 5. 复跑命令

```bash
PPY=services/ai/.venv/bin/python          # neo4j / psycopg2 / pymysql 驱动都在这个 venv 里
$PPY tools/seed_perf_volume.py                                          # 4-C1 基准表, 幂等
$PPY tools/e2e_federation_graph.py --base http://127.0.0.1:3110         # 4-A1/A2/A3/A4/B1/B2 → 20 项检查
$PPY tools/e2e_federation_perf.py  --base http://127.0.0.1:3110 --runs 20   # 4-C1 延迟与基线核对
node tools/e2e_guide_browser.cjs   --base http://127.0.0.1:3110         # 4-A4 跨源向导真浏览器 34 项
python3 tools/e2e_policy_federation.py --base http://127.0.0.1:3110     # 策略下推
```

前置：Core/AI Plane 已启动；`trace`、`eam`、`wms`、`lims` 均已注册并扫描成功。若向导里选不到 `lims`，
先补角色授权再重扫（`POST /api/v1/admin/grants/datasource`、`POST /api/v1/datasources/5/introspect?wait=true`）。

## 6. 已知限制

1. Neo4j 侧走"抽取物化"：节点标签/关系类型投影成 DuckDB 表参与 JOIN，投影有行数上限，超限时
   `truncated=true` 会在页面上标出；关系表侧仍是直连下推，两种模式在结果面板上分别标注，不混为一谈。
2. 4-C1 的万行级条件由独立基准表满足（§3），业务演示表本身仍是千行级；十万行级驱动表未做压测，
   当前结论只覆盖“每源 1–6 万行”。
3. 跨源写入不在范围内：联邦视图只读，落库/建表走指标 3 与解析入库链路。

## 7. 本次验收发现并修复的问题

1. **达梦源在向导里选不到**（复跑 `e2e_guide_browser.cjs` 时才暴露）：`lims` 数据源角色授权缺失，
   联邦目录按 `datasource_grant` 过滤后直接不返回它；10-27 那次 34/34 是在授权还在时跑的。
   已通过 `POST /admin/grants/datasource {role: admin/modeler, datasource: lims}` 恢复授权并重新扫描
   （10 表 / 63 列），复跑 34/34 通过。同时给 `tools/e2e_federation_graph.py` 加了
   `catalog.dameng_available` 断言 + 缺授权时自动补授，避免这类配置漂移再次悄悄发生。
2. **视图参数缺失时报错被当成"快"**：性能脚本第一版没传 `$f0`，20 次都命中 422 `federation.param_missing`
   却仍在统计延迟。现在脚本对每个用例断言 HTTP 200，参数缺失会直接失败而不是给出漂亮的毫秒数。
3. **重跑脚本会抹掉浏览器证据**：`federation-graph.json` 里 `browser.*` 两项与 `browser_walkthrough`
   是人工走查写入的，脚本重写时会丢失。已改为读取旧文件并保留这些条目。
4. **4-B1 之前只有"重复执行结果一致"，没有"源库变更后反映最新"**：现已在脚本里真实写入探针行 →
   视图计数 +1 → 删探针 → 与基线逐行相同，探针行用完即删（`alarm_id=900001`，验收后可核对残留）。
