# 05 API 契约

两组 API:

- **Core API** (`/api/v1`, Clojure/Reitit): 面向前端, 会话认证, Malli 校验请求与响应, 自动生成 OpenAPI (`/api/v1/openapi.json`)。
- **AI Plane 内部 API** (`/internal/v1`, FastAPI): 只被 Core 调用, 服务间 token + 内网, Pydantic 校验, FastAPI 自动生成 OpenAPI。

## 1. 通用约定

| 项 | 约定 |
|----|------|
| 格式 | JSON (`application/json`), 键名 `snake_case`; 前端可用 `application/transit+json` (Muuntaja 协商) |
| 认证 | `POST /auth/login` 下发 HttpOnly Cookie (session), 或企业 SSO (OIDC, Phase 4); 写操作需 `X-CSRF-Token` |
| 分页 | `?page=1&page_size=20`, 响应 `{items, total, page, page_size}` |
| 乐观锁 | 可编辑对象带 `revision`, 更新时必须回传, 冲突返回 409 |
| 追踪 | 每个响应头带 `X-Trace-Id`; 错误体中也带 `trace_id` |
| 时间 | ISO 8601, 带时区 |

错误体:

```json
{"error": {"code": "plan.dimension_not_allowed", "message": "指标“退货率”不支持按“批次号”分析", "details": {"path": ["dimensions", 0]}, "trace_id": "01J8..."}}
```

| HTTP | 场景 |
|------|------|
| 400 | 请求结构错误 (`request.invalid`) |
| 401 / 403 | 未登录 / 无功能权限 |
| 404 | 对象不存在或无权看到 (不区分) |
| 409 | revision 冲突, ref 重复 |
| 422 | 业务校验失败 (语义发布校验、计划校验) |
| 429 | 问数限流 |
| 502 / 504 | AI Plane 或数据源异常 / 超时 |

## 2. Core API

### 2.1 认证与当前用户

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/auth/login` | `{username, password}` → 200 `{id, display_name}` + Session Cookie |
| POST | `/auth/logout` | |
| GET | `/me` | `{id, display_name, roles, permissions, attributes_summary}` |

### 2.2 问数

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/conversations` | 当前用户会话列表 |
| POST | `/conversations` | `{title?}` → `{id}` |
| PATCH | `/conversations/{id}` | 改标题 / 置顶 / 归档 |
| GET | `/conversations/{id}/runs` | 会话内全部 Run (按时间) |
| POST | `/conversations/{id}/ask` | **问数, 返回 SSE 流** (见 §2.3) |
| GET | `/runs/{run_id}` | Run 完整 trace (按权限裁剪 SQL 可见性) |
| POST | `/runs/{run_id}/rerun` | `{plan_patch}` 修改口径后重跑, 返回 SSE (跳过规划, 直接审批) |
| POST | `/runs/{run_id}/feedback` | `{rating: 1|-1, reasons[], comment?}` |
| GET | `/runs/{run_id}/export?format=csv|xlsx` | 导出完整结果 (需 `export` 权限, 审计) |
| GET | `/suggestions` | 首页推荐问题 (按角色、热门指标) |

`POST /conversations/{id}/ask` 请求:

```json
{
  "question": "上个月华东大区各产品线销售收入同比",
  "clarify_answer": null,
  "options": {"stream": true}
}
```

`clarify_answer` 用于回应澄清: `{"run_id": "run_...", "option_index": 1}` 或 `{"run_id": "...", "plan": {...完整计划}}`。

### 2.3 SSE 事件

`Content-Type: text/event-stream`, 每个事件 `event: <type>\ndata: <json>\n\n`。事件按顺序出现, 其中 `clarify` / `answer` / `error` 之后必为 `done`。

| event | data | 说明 |
|-------|------|------|
| `run` | `{run_id, release_id, as_of}` | Run 已创建 |
| `stage` | `{stage: understanding|planning|approving|reading|querying|analyzing, message}` | 进度 (`reading`: 正在查阅资料, 按资料回答时) |
| `plan` | `{plan, assumptions, evidence, injected_filters_summary}` | 审批后计划 (注入过滤只给摘要, 如"已按你的数据权限限定为华东大区") |
| `clarify` | `{reason, question, options[{label, description}], partial_plan}` | 需要用户选择 |
| `sql` | `{sql, datasource: {code, name}}` | 仅 `sql.view` 权限用户可见, 否则省略 |
| `result` | `{columns[{name, label, ref, type, format}], rows, row_count, truncated}` | 数据 |
| `chart` | `{chart_type, encoding, echarts_option?}` | 图表规格 |
| `answer_delta` | `{text}` | 叙述流式片段 |
| `answer` | `{text, highlights[{label, value, delta?}], followups[]}` | 叙述完成 (数字核对后的最终版) |
| `answer` (按资料回答) | `{text, doc: {mode: llm\|extractive, text, sources[{n, kind: document\|semantic, title, location, content, document_id?, chunk_id?, ref?, cited}]}}` | 03 §11; 之前没有 `plan`/`sql`/`result` 事件, run 的 `intent` 为 `doc_answer` |
| `answer` (拒答附资料) | `{text, reject{...}, related[{n, title, location, content, document_id, chunk_id}]}` | 没有对应指标而拒答时, 附上资料中的相关内容 |
| `error` | `{code, message, stage}` | |
| `done` | `{status, timings}` | 结束 |

客户端断线重连: `GET /runs/{run_id}/events?after=<seq>` 回放已产生的事件 (事件 10 分钟内保存在内存环形缓冲区)。

### 2.4 数据源

连接、扫描与取样都由 AI Plane 执行 (它持有业务库网络与解密权限), Core 负责记录、权限、审计与扫描结果存储。
密码以 AES-256-GCM 加密 (`nonce(12) ‖ 密文 ‖ tag`, AAD = `datasource:<tenant_id>:<code>`, 主密钥 `ASKDATA_MASTER_KEY`), 任何接口都不返回密码或密文。

| 方法 | 路径 | 权限 | 说明 | 状态 |
|------|------|------|------|------|
| GET | `/datasources` | model.edit | 列表 `{items[{id, code, name, type, conn{host,port,database,user}, status: draft\|active\|error, readonly_verified, last_checked_at, last_error, has_password, table_count, introspected_at, scan_status (最近一次扫描: running\|succeeded\|failed)}]}` | ✔ |
| GET | `/datasources/{id}` | model.edit | 单个 (同上) | ✔ |
| POST | `/datasources` | datasource.manage | `{code, name, type: postgresql\|mysql, conn{host,port?,database,user}, password, max_rows?, timeout_ms?}`; 编码 `^[a-z][a-z0-9_]{1,30}$` 且不可修改; 重复 → 409; 自动授权给 admin / modeler 角色; 通知 AI Plane 重新读取数据源 | ✔ |
| POST | `/datasource-tests` | datasource.manage | 保存前测试 `{type, conn, password}` (只用于本次, 不落库) → `{ok, latency_ms, version, readonly, readonly_detail, error?}` | ✔ |
| PATCH | `/datasources/{id}` | datasource.manage | `{name?, conn?, password?, max_rows?, timeout_ms?}`; 密码留空表示不修改 | ✔ |
| DELETE | `/datasources/{id}` | datasource.manage | 删除 (扫描结果与授权级联删除, 问数记录保留、`datasource_id` 置空); 工作区 (未废弃) 或生效版本里仍有数据集引用时 409 `datasource.in_use` | ✔ |
| POST | `/datasources/{id}/test` | datasource.manage | 按保存的配置测试 (与问数相同的解析路径) → 同上, 结果写入 `status / readonly_verified / last_error` | ✔ |
| POST | `/datasources/{id}/introspect[?wait=true]` | datasource.manage | **后台扫描**: 立即返回 202 + 扫描记录 `{id, status: running, …}`, 后台扫描 Schema、替换已保存的表/字段, 并与上一次扫描对比表结构变化、找出受影响的语义对象; 同一数据源已有扫描在跑 → 409 `scan.running`; `wait=true` 时同步执行完返回 200 (脚本用) | ✔ |
| GET | `/datasources/{id}/scans?limit=10` / `/datasources/{id}/scans/{scan_id}` | model.edit | 扫描记录 `{id, status, started_at, finished_at, started_by (空 = 定时任务), summary{tables, columns, duration_ms, profile_errors, changes, impacts}, changes{tables_added, tables_removed, columns_added, columns_removed, columns_changed[{schema, table, column, before, after, pk_before, pk_after}]} (首次扫描为 null), impacts[{kind, ref, label, reason}], error}` | ✔ |
| GET | `/datasources/{id}/tables?q=` | model.edit | 表列表 `{items[{id, schema_name, table_name, comment, row_estimate, column_count, dataset}]}`; `dataset` = 已建模时对应的数据集 ref | ✔ |
| GET | `/tables/{table_id}` | model.edit | 表 + 列 `{columns[{column_name, data_type, nullable, is_pk, fk_ref, comment, profile{null_ratio, distinct_in_sample, samples[], fk_source: declared\|inferred}}]}` | ✔ |
| GET | `/tables/{table_id}/sample?limit=20` | model.edit | 样例数据 (≤ 100 行, 走同一 SQL Guard) → `{columns, rows, sql}` | ✔ |
| — | 定时重新扫描 | | Core 配置 `ASKDATA_RESCAN_HOURS` (默认 0 = 关闭): 每隔 N 小时对所有可用、扫描过的数据源发起后台扫描, 发现变化时在数据源页提示 | ✔ |

### 2.5 语义模型 (工作区)

编辑只改工作区 (`sm_object` / `sm_term`), 发布后才对问数生效。读写均需 `model.edit`。"状态"列: ✔ 已实现, ◐ 部分实现, ○ 未实现。

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/semantic/objects?kind=metric&q=` | 列表 `{items[{kind, ref, label, type, owner, tags, status, revision, updated_at, pending}]}`; `pending` = 相对生效版本有未发布变更 | ✔ |
| GET | `/semantic/objects/{ref}` | `{object, definition, used_by{metrics, terms}, terms[], history[]}` (修改历史内联返回, 不单独提供 `/history`) | ✔ |
| POST | `/semantic/objects` | `{kind, definition}`, `ref/label` 在 definition 内; Malli 结构校验 → 422 `object.ref` / `object.schema`; ref 已存在 → 409 | ✔ |
| PUT | `/semantic/objects/{ref}` | `{definition, revision, note?}` 全量更新, 乐观锁冲突 → 409 `object.revision_conflict`; ref 不可改; 对已废弃对象保存即恢复为草稿 | ✔ |
| POST | `/semantic/objects/{ref}/deprecate` | `{revision}` 标记废弃, 同时删除直接指向它的同义词 → `{ref, revision, terms_removed}` | ✔ |
| POST | `/semantic/preview` | 指标试算: `{metric (可为未保存的定义), dimension?, time: this_year\|last_month\|last_quarter\|last_12_months\|last_year, grain?}` → 执行结果 + `chart` + `text` + `sql`; 定义导致 SQL 执行失败 → 422 `preview.sql_failed`。计划仍经 Core 校验、行级权限审批与签名 | ✔ |
| GET | `/semantic/meta` | 编辑器下拉数据: `{datasets, dimensions (含 value_labels), metrics, reachable{ds → [ds]}}` | ✔ |
| GET | `/semantic/changes` | 工作区相对生效版本的变更 `{added, changed, removed, count}` (对象级, 同义词记为 `term:<词>`) | ✔ |
| POST | `/semantic/validate` | 对工作区执行发布校验 (本地引用/环检查 + AI Plane 编译与 EXPLAIN) → `{ok, errors[{ref, code, message}], warnings[]}` | ✔ |
| GET | `/semantic/terms?status=approved\|draft\|rejected\|all` | 同义词列表 `{items[{id, text, kind: synonym\|value_alias\|ambiguous, target, target_text, status, source, broken, created_by_name, created_at}]}`; `broken` = 目标对象不存在或已废弃; 默认只返回 approved | ✔ |
| POST / PUT `/{id}` / DELETE `/{id}` | `/semantic/terms` | `{text (≤ 40 字), kind, target}` 新建 / 修改 / 删除; target: synonym = ref, value_alias = `{dim, values[]}`, ambiguous = ref 数组 (≥ 2 个指标); 目标须是工作区里未废弃的对象 → 否则 422 `term.target`; 说法已是某对象的名称 → 422 `term.redundant` / `term.conflict` | ✔ |
| POST | `/semantic/terms-review` | `{ids[1..500], status: approved\|rejected}` 批量审核草稿 (问数澄清 “你是想看…吗?” 选中后生成的建议 `source=suggested`) | ✔ |
| POST | `/semantic/terms-import` | `{csv, dry_run?}` CSV 每行 `说法,类型,目标` (类型写 同义词/值别名/歧义词; 值别名目标写 `维度=值1\|值2`, 歧义词写 `指标1\|指标2`; 首行是表头时跳过; 最多 2000 行) → `{rows, valid, imported, errors[{line, text, message}], preview[]}`; `dry_run` 只校验 | ✔ |
| GET | `/semantic/terms-export` | 导出 CSV (UTF-8 BOM, 可直接用 Excel 打开) | ✔ |
| POST | `/semantic/link-test` | `{question, source?: workspace\|release}` 测试链接: 规则 + 向量召回 → `{normalized, links[{span, start, end, targets[{kind, ref, label, values?, via, via_label}]}], residual[{text, candidates[{kind, ref, label, text, source, score, values?}]}], time, draft, vectors}` (`draft` = 规则草稿计划, `vectors` = 向量召回是否可用); 不调用大模型 | ✔ |
| POST | `/semantic/bootstrap` | `{datasource_id, table_ids[1..50]}` 从扫描结果生成数据集/维度/关系草稿 (确定性规则, 见 01 §4 “从 Schema 生成草稿”) → `{created[{kind, ref, label}], inferred_relationships[], measures[{dataset, column, label}], skipped[{ref, reason}]}`。同一数据源下已建模的表跳过; 以前生成后又废弃的对象沿用原 ref 恢复为草稿; 指标不自动生成, 数值列作为 `measures` 候选返回。中文标签取自表/列注释, 由大模型补全标签待实现 | ◐ |
| POST | `/semantic/labels-suggest` | `{refs?}` 名称不含汉字的数据集/维度 (refs 限定范围) → 大模型给出中文名称建议, 不写入 → `{model, items[{ref, kind, current, suggested (null = 看不出含义), name, table, table_label, data_type, comment, samples}]}`; 没有配置大模型 → 409 `llm.unavailable` | ✔ |
| POST | `/semantic/labels-apply` | `{items[{ref, label}]}` 批量改名称 (写工作区草稿, 名称为空或没变的跳过, ≤ 40 字) → `{updated, refs}`; 审计 `semantic.labels` | ✔ |
| GET | `/semantic/structure` | 数据集与关系页: `{datasets[{ref, label, status, revision, pending, definition, metric_count, schema_table{id, datasource_id}}], dimensions[...], relationships[...]}` | ✔ |
| GET | `/semantic/values?dim=dim.region&q=华` | 值索引查询 | ○ |
| POST | `/semantic/values/refresh` | `{dims?}` 刷新值索引 | ○ |
| GET | `/semantic/graph?focus=&depth=1..3&source=release\|workspace&terms=true` | 知识图谱 (自动生成, 只读): `{nodes[{id, kind, label}], edges[{source, target, rel, analysis?}], focus, index[], health{counts, isolated, dangling_terms, metrics_without_synonyms}}`。无 focus 时为全景 (不含同义词节点与 “可按…分析” 边); 有 focus 时沿结构边展开 depth 步并补上与 focus 直接相连的 “可按…分析” 边 | ✔ |

### 2.6 发布

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/releases` | 历史发布 `{items[{id, version_label, notes, snapshot_hash, published_at, published_by, active}]}` | ✔ |
| GET | `/releases` | 附带 `activated_at` (为空 = 从未生效的候选版本) 与该版本最近一次评测 `eval_run_id / eval_status / eval_summary` | ✔ |
| POST | `/releases` | `{version_label?, notes?, activate? = true}` → 校验 → 快照 → 激活 (需 `model.publish`); 版本号留空按 `YYYY-MM-DD-n` 生成; 校验失败 422 `model.invalid` + `errors`; 版本号重复 409。**发布前评测**: `activate: false` 只生成候选版本 (问数不受影响) → `POST /eval/runs {release_id}` 评测 → `POST /releases/{id}/activate` 激活; 返回 `{release_id, version_label, activated, warnings}` | ✔ |
| POST | `/releases/{id}/activate` | 激活候选版本 / 回滚 (需 `model.publish`, 写审计 `release.activate`); 记录首次激活时间; 版本快照与当前工作区一致时, 工作区草稿随之标为已发布 | ✔ |
| GET | `/releases/{id}/diff?against=previous\|workspace\|{id2}` | 版本对比 (需 `model.edit`): 默认相对上一个版本; `workspace` = 工作区相对该版本改了什么 → `{base{id, version_label}, target{…}, count, added[{kind, ref, label, definition}], removed[…], changed[{kind, ref, label, fields[{path: "measure.expr", before, after}]}]}` (嵌套对象逐层展开, 数组整体比较) | ✔ |

### 2.7 权限与管理

用户/角色/数据权限需 `policy.manage`, 审计需 `audit.read`, 问数运营需 `eval.run`。所有写操作记审计, 权限修改立即生效 (问数每次重新读取策略)。

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/admin/users` | `{items[{id, username, display_name, email, roles[], attributes{}, status, last_login_at}], roles[{id, code, name, permissions[], user_count}], permissions[]}` | ✔ |
| POST / PUT `/{id}` | `/admin/users` | `{username (仅新建), display_name, email?, password? (新建必填, 修改留空不改, ≥ 8 位), roles[], attributes{键 → 值或值数组}, status: active\|disabled}`; 属性去空去重, 键须为小写标识符; 不能停用自己、不能去掉自己的 admin 角色; 用户名重复 409。不提供删除 (停用) | ✔ |
| POST / PUT `/{id}` | `/admin/roles` | `{code (仅新建), name, permissions[]}`; admin 角色须保留 `policy.manage` | ✔ |
| GET | `/admin/policies` | `{row_policies[{id, name, role_id, dim_ref, dim_label, op, value_expr, scope{datasources}, exempt_role_ids, enabled}], column_policies[{id, role_id, role, dim_ref, dim_label, mode}], sensitive_dimensions[{ref, label, sensitive}], metric_grants[], datasource_grants[{role, datasource}], datasources[], roles[]}` | ✔ |
| POST / PUT `/{id}` / DELETE `/{id}` | `/admin/policies/row` | 行级策略 `{name, role_id? (空 = 所有角色), dim_ref, op: in\|=, value_expr: ${user.<属性>} 或 JSON 数组, datasources[]?, exempt_role_ids[]?, enabled}`; 维度须在生效版本中 | ✔ |
| POST / DELETE `/{id}` | `/admin/grants/metric` | `{role, selector: * \| metric.xxx \| tag:标签, effect: allow\|deny}`; deny 优先 | ✔ |
| POST | `/admin/grants/datasource` | `{role, datasource, granted}` 授权 / 取消 | ✔ |
| POST | `/admin/policies/simulate` | `{user_id, question}` 以该用户身份理解问题 (调用 AI Plane 规划, 不执行 SQL) → `{user, plan{intent, metrics, dimensions, filters, clarify, reject}, decision{result: approved\|denied, message, rule, injected[], column_masks[{ref, label}], injected_summary (行级过滤 + 脱敏说明), datasources} \| null}` | ✔ |
| GET | `/admin/audit?action=&actor_id=&object_id=&from=&to=&page=&size=` | 审计查询, `action=x` 同时匹配 `x` 与 `x.*`; `from/to` 为 ISO 时间 (左闭右开) → `{items[{id, at, actor, action, object_type, object_id, detail}], total, actions[]}` | ✔ |
| GET | `/admin/runs?kind=all\|failed\|rejected\|clarified\|disliked&days=30&open_only=` | 问数运营: 失败/拒答/澄清/差评的问答 (排除评测产生的), 带原因 (`reason`) 与差评处理状态 | ✔ |
| GET | `/admin/runs/{id}` | 问答追溯 (需 `eval.run` 或 `audit.read`): 提问人、版本与基准日、计划 (带名称)、审批注入与脱敏、SQL 与参数 (有 `sql.view` 才返回)、结果预览、回答/澄清/拒答/错误、理解过程、耗时、大模型调用、反馈、相关审计; 查看他人问答记审计 `run.view` | ✔ |
| POST | `/admin/runs/{id}/review` | `{status: open\|accepted\|dismissed}` 处理差评 | ✔ |
| POST | `/admin/cases-from-run` | `{run_id, code, expect_intent, expect_metrics[]?, title?}` 把问答加为验收用例 (沿用提问人与基准日, 标签 `ops`), 同编号再加为更新 | ✔ |
| POST / PUT `/{id}` / DELETE `/{id}` | `/admin/policies/column` | 列级策略 `{role_id? (空 = 所有角色), dim_ref, mode: allow\|mask\|deny}`; 同一 (角色, 维度) 已有 → 409; 维度须在生效版本中; 立即生效。规则见 03 §6.1 | ✔ |

### 2.8 评测

需 `eval.run`。

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/eval/cases` | `{items[{id, code, title, question, as_user, as_of, history, tags, expect, expected_intent, compare, golden_sql, golden_datasource, enabled, last_passed, last_at, last_eval_run_id}]}` | ✔ |
| POST | `/eval/cases-import` | `{yaml}` 或 `{demo: true}` (仓库 `demo/acceptance.yaml`); 由 AI Plane 解析, 按 `code` 新增或更新 → `{total, created, updated}` | ✔ |
| PATCH / DELETE | `/eval/cases/{id}` | `{enabled}` 启用 / 停用; 删除 | ✔ |
| POST | `/eval/runs` | `{release_id?, case_codes[]?, tags[]?, notes?}` → `{id, total}`; 后台逐题以用例的提问人身份走真实问数链路 (审计标注 `eval_run`), 已有运行中 → 409 | ✔ |
| GET | `/eval/runs` / `/eval/runs/{id}` | 列表 `{items[{id, release_id, version_label, status, summary, notes, started_by_name, started_at, finished_at}]}` / 详情 `{status: running\|passed\|failed, summary{total, done, passed, failed, duration_ms, by_tag, by_check}, results[{code, passed, checks[{name, ok, message}], actual{intent, plan, sql, chart, …}, run_id, duration_ms}]}` | ✔ |
| — | 发布前评测 | 以 “候选版本” 实现: `POST /releases {activate: false}` → `POST /eval/runs {release_id}` → `POST /releases/{id}/activate` (不另设工作区评测) | ✔ |

### 2.9 知识库

管理需 `kb.manage` (admin、modeler); 提取与采纳口径建议另需 `model.edit`。问数时的检索与回答在 `/conversations/{id}/ask` 里进行 (§2.3), 按用户可见范围过滤。

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/kb/documents` | `{items[{id, title, file_name, mime_type, size_bytes, status: pending\|parsed\|indexed\|failed, roles[], tags[], chunk_count, char_count, page_count, error, warnings[], uploaded_by_name, created_at, indexed_at}], roles[{code, name}]}` | ✔ |
| POST | `/kb/documents` | `{file_name, content_base64, title?, roles[]?, tags[]?}` → 202 + 文档 (后台解析, 前端轮询列表); `?wait=true` 解析完再返回 201。不支持的类型/旧版 Office 422, > 20 MB 413, 同一内容已上传 409 `kb.duplicate` | ✔ |
| GET / PUT / DELETE | `/kb/documents/{id}` | 详情; `{title?, roles[]?, tags[]?}` 修改标题与可见范围; 删除 (片段一并删除, 通知 AI Plane 移除索引) | ✔ |
| POST | `/kb/documents/{id}/reprocess` | 重新解析 (202; `?wait=true`) | ✔ |
| GET | `/kb/documents/{id}/chunks?q=&limit=` | `{items[{id, ordinal, content, metadata{location, page\|heading\|sheet+rows\|slide+title}}]}` | ✔ |
| GET | `/kb/documents/{id}/file` | 下载原文件 | ✔ |
| POST | `/kb/search` | `{query, document_ids[]?, k?}` 检索测试 (全部可用资料) → `{hits[{chunk_id, document_id, title, location, content, score, vector, keyword, matched[], relevant, strong}], kind: knowledge\|maybe\|data, mode: hybrid\|keyword, documents}` | ✔ |
| POST | `/kb/suggestions` | `{document_ids[]}` → `{items[{id, type: synonym\|definition\|new_metric, status: new\|conflict, message?, source{document_id, chunk_id, title, location, quote}, …}], model, chunks, batches, failed_batches, truncated}`; 没有大模型 409 `llm.unavailable` | ✔ |
| POST | `/kb/suggestions/apply` | `{items[{type: synonym, text, target} \| {type: definition, ref, text}]}` → `{applied, failed[{type, text\|ref, message}]}`; 写入工作区 (同义词来源 `document`), 发布后生效 | ✔ |

## 3. AI Plane 内部 API

所有请求头 `Authorization: Bearer <service-token>`, `X-Trace-Id`。

### 3.1 `POST /internal/v1/plan`

```json
// request
{
  "run_id": "run_01J8...",
  "tenant_id": 1,
  "release_id": 42,
  "question": "那华北呢?",
  "history": [{"question": "上个月华东大区销售收入", "plan": {...}}],   // 最近 3 轮
  "locale": "zh-CN",
  "today": "2026-09-23"
}
// response 200
{
  "normalized_question": "上个月华北大区销售收入",
  "plan": { /* QueryPlan */ },
  "attempts": 1,
  "llm_calls": [{"node": "plan", "model": "…", "prompt_version": "plan@3", "context_hash": "…", "in_tokens": 2310, "out_tokens": 180, "ms": 1840}],
  "timings": {"normalize_ms": 420, "link_ms": 12, "retrieve_ms": 35, "plan_ms": 1840, "validate_ms": 3}
}
```

### 3.2 `POST /internal/v1/execute`

```json
// request: 规范化后的 Approved Plan 字符串 + 对该字符串的 HMAC (02 §4)
{"payload": "{\"approved\":{...},\"plan\":{...}}", "signature": "hmac-sha256:..."}
// response 200
{
  "sql": "WITH g1 AS (...) SELECT ... LIMIT 101",          // 展示用, 参数为 :pN
  "params": {"p1": "completed", "p2": "华东大区", "p3": "2026-08-01", "p4": "2026-09-01"},
  "dialect": "postgres",
  "datasource": "erp",
  "windows": {"cur": ["2026-08-01", "2026-09-01"], "prev": ["2025-08-01", "2025-09-01"]},
  "columns": [{"name": "product_category", "ref": "dim.product_category", "type": "string"},
              {"name": "sales_revenue", "ref": "metric.sales_revenue", "type": "decimal", "format": {"unit": "元"}}],
  "rows": [["感冒类", 12345678.9]],
  "row_count": 4, "truncated": false,
  "warnings": [],
  "timings": {"compile_ms": 8, "guard_ms": 3, "exec_ms": 212}
}
// 错误: 400 signature_invalid | 422 guard.violation | 504 datasource.timeout | 502 datasource.error
```

`approved.column_masks` 里的维度列在返回前脱敏, 列上带 `"masked": true` (03 §6.1)。

### 3.3 `POST /internal/v1/narrate`

```json
// request
{"run_id": "...", "question": "...", "plan": {...}, "metric_definitions": [{"ref": "...", "label": "...", "definition_text": "..."}],
 "result": {"columns": [...], "rows": [...], "row_count": 4, "truncated": false}, "stream": true}
// response: text/event-stream  answer_delta* → chart → answer
```

### 3.4 其他

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/internal/v1/compile` | 只编译不执行 (语义预览、评测、`/admin/policies/simulate`) |
| POST | `/internal/v1/datasource/test` | `{code}` (已保存) 或 `{config}` (保存前) → `{ok, latency_ms, version, readonly, readonly_detail, error?}` |
| POST | `/internal/v1/introspect` | `{code, profile?}` → `{tables[{schema, name, type, comment, row_estimate, columns[{name, ordinal, data_type, nullable, is_pk, fk_ref, comment, profile}]}], duration_ms}`; 未声明的外键按 `<表>_id` 命名推断 |
| POST | `/internal/v1/sample` | `{code, schema_name, table, limit ≤ 100}` → `{columns, rows, sql}` |
| POST | `/internal/v1/datasources/reload` | 重新读取数据源配置 (Core 登记/修改/删除后调用; 另有 30 s 定时刷新) |
| POST | `/internal/v1/values/build` | `{release_id, dims}` → 值索引 |
| POST | `/internal/v1/releases/{id}/load` | 预热快照缓存 |
| POST | `/internal/v1/preview` | 指标试算: 签名负载 `{plan, approved, snapshot}` (快照为工作区草稿), 返回同 execute + `chart` + `text` |
| POST | `/internal/v1/model/validate` | `{snapshot, explain}` → 逐个指标编译, 可选在数据源上 EXPLAIN → `{ok, errors, warnings}` |
| POST | `/internal/v1/link` | `{release_id \| snapshot, question}` 测试链接 (Core `/semantic/link-test` 调用) |
| POST | `/internal/v1/labels/suggest` | `{items[{ref, kind, name, table?, table_label?, comment?, data_type?, samples?}]}` → `{labels[{ref, label\|null}], llm_calls, model}`; 没有大模型 409 `llm.unavailable` |
| POST | `/internal/v1/kb/parse` | `{file_name, content_base64}` → `{chunks[{ordinal, content, metadata, chars}], chars, pages?\|sheets?\|slides?, warnings[], ms}`; 解析失败 422 (`kb.unsupported` / `kb.legacy_format` / `kb.no_text` / `kb.corrupt` / `kb.encrypted` …) |
| POST | `/internal/v1/kb/index` | `{document_ids, remove?}` → 从元数据库 (重新) 加载这些文档的片段并计算向量 `{documents, chunks, embedded, ms}`; `remove` 时从内存移除 |
| POST | `/internal/v1/kb/search` | `{query, doc_ids, k}` → `{hits, kind, tokens, mode, ms}`; `doc_ids` 为空时只判断问法 (03 §11.2–11.3) |
| POST | `/internal/v1/kb/answer` | `{question, sources[{n, title, location, content, strong, kind}]}` → `{found, text, cited[], mode: llm\|extractive, llm_calls, number_check?, citation_check?}` (03 §11.4) |
| POST | `/internal/v1/kb/extract` | `{chunks[{n, title, location, content}], objects{metrics[{ref, label, synonyms, definition}], dimensions[…]}}` → `{synonyms, definitions, new_metrics, llm_calls, batches, failed_batches, model}`; 没有大模型 409 |
| POST | `/internal/v1/eval/parse` | `{yaml}` → `{cases[]}` 解析验收用例 (与 `eval/run_planner.py` 同一格式) |
| POST | `/internal/v1/eval/check` | `{expect, actual, golden?}` → `{checks[{name, ok, message}]}` 逐项判定 (意图 / 计划 / 图表 / 结果 vs 标准 SQL) |
| GET | `/internal/v1/health` | `{status, llm, embedding, vector_store: pgvector\|memory\|null, datasources}` |

## 4. 契约测试

- `contracts/` 目录存放 JSON 示例 (请求/响应/QueryPlan 正反例/SSE 事件序列)。
- Core: `clojure -X:test` 用 Malli 校验全部示例; AI Plane: `pytest tests/contracts` 用 Pydantic 校验同一批文件。
- CI 中任一端对示例校验结果与文件名约定 (`*.valid.json` / `*.invalid.json`) 不符即失败。
