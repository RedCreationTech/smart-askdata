# 02 QueryPlan 协议 1.0

> ADR-003: QueryPlan 是系统核心协议, 分离"理解"与"执行"。

## 1. 设计约束

1. **只引用语义对象**: QueryPlan 中不出现任何表名、列名、SQL 片段。模型能说的只有 `metric.*` `dim.*` 以及维度值。
2. **可完整表达, 可完整校验**: 每个字段都有闭合的取值集合, 能被 Malli (Clojure) 与 Pydantic (Python) 双端严格校验, 未知字段拒绝。
3. **显式默认值**: 模型或规划器替用户做的任何默认假设 (时间范围、排序、Top N) 必须写入 `assumptions`, 最终展示给用户并可一键修改。
4. **可签名**: Core 审批后的计划计算 `plan_hash` (规范化 JSON 的 SHA-256), 执行层只执行带有效签名的计划。
5. **规范形式**: 线上传输为 JSON, 键名 `snake_case`; Clojure 侧通过 Muuntaja 转换为 kebab-case 关键字, 规范化序列化时再转回。

## 2. 结构

```jsonc
{
  "version": "1.0",
  "intent": "metric_query",          // metric_query | detail_query | clarify | reject
  "question": "上个月华东大区各产品线销售收入同比",
  "release_id": 42,                  // 基于哪个语义模型 Release 规划

  "metrics": [
    {"ref": "metric.sales_revenue"}
  ],
  "dimensions": [
    {"ref": "dim.product_category"}
  ],
  "time": {
    "dimension": null,               // null = 每个指标使用自己的 time_dimension (metric_time)
    "range": {"type": "relative", "unit": "month", "offset": -1, "count": 1},
    "grain": null                    // 需要按时间分组时: day|week|month|quarter|year
  },
  "filters": [
    {"ref": "dim.region", "op": "in", "values": ["华东大区"]}
  ],
  "compare": [
    {"type": "yoy"}                  // yoy | mom | pop | share
  ],
  "having": [],                      // [{"metric": "metric.sales_revenue", "op": ">", "value": 1000000}]
  "order_by": [{"ref": "metric.sales_revenue", "dir": "desc"}],
  "limit": 100,

  "detail": null,                    // 仅 detail_query 使用, 见 §2.4

  "clarify": null,                   // 仅 intent=clarify
  "reject": null,                    // 仅 intent=reject

  "assumptions": [
    {"field": "order_by", "text": "按销售收入从高到低排序", "source": "default"}
  ],
  "evidence": [
    {"span": "华东", "target": "dim.region=华东大区", "via": "value_index", "score": 0.98},
    {"span": "销售收入", "target": "metric.sales_revenue", "via": "exact", "score": 1.0}
  ],
  "confidence": 0.91
}
```

### 2.1 time

| `range.type` | 字段 | 语义 |
|--------------|------|------|
| `relative` | `unit`, `offset`, `count` | 以"执行日"为锚, 完整自然周期。`offset=-1,count=1,unit=month` = 上个自然月; `offset=-2,count=3,unit=month` = 近三个完整月 (不含本月) |
| `to_date` | `unit` | 本周/本月/本季/本年至今 (MTD/QTD/YTD) |
| `absolute` | `start`, `end` | ISO 日期, 左闭右开 |
| `all` | — | 不限时间 (需在 `assumptions` 中说明) |

锚定日期 `as_of` 由 Core 在审批时写入 `approved.as_of` (而非模型), 保证可重放。
一个 QueryPlan 只有一个时间范围; "今年和去年对比" 用 `compare: yoy` 表达, 而不是两个范围。

### 2.2 filters

```json
{"ref": "dim.xxx", "op": "=|!=|in|not_in|>|>=|<|<=|between|like|is_null|not_null", "values": [...]}
```

- `categorical` 维度的值必须能在值索引中找到 (大小写/全半角规范化后精确匹配), 否则校验失败并转入澄清。
- 值一律为 **存储值** (如 `released` 而非"已放行"); 链接阶段负责把展示值/别名换成存储值。
- `like` 只允许前后缀通配, 由编译器生成参数化 SQL。
- 过滤只能作用于维度, 不能作用于指标 (指标条件使用 `having`)。

### 2.3 compare

| type | 含义 | 结果列 |
|------|------|--------|
| `yoy` | 同比, 同一范围向前平移 1 年 | `<m>`, `<m>__prev`, `<m>__yoy_pct` |
| `mom` | 环比, 向前平移 1 个 `range.unit` (仅 relative/to_date) | `<m>`, `<m>__prev`, `<m>__mom_pct` |
| `pop` | 与上一个等长区间对比 | 同上 |
| `share` | 占比, 当前指标在所选维度下占总体比例 (仅 additive 指标) | `<m>__share` |

### 2.4 detail (明细查询)

```json
{
  "entity": "ds.batch",
  "fields": ["dim.batch_no", "dim.material_name", "dim.line_name", "dim.batch_end_date"],
  "max_rows": 200
}
```

明细查询只能输出维度字段, 行数上限默认 200 (UI 分页, 导出受权限控制)。

### 2.5 clarify / reject

```json
"clarify": {
  "reason": "ambiguous_term",            // ambiguous_term | missing_value | missing_metric | low_confidence
  "question": "“业绩”是指以下哪一个?",
  "options": [
    {"label": "销售收入", "patch": {"metrics": [{"ref": "metric.sales_revenue"}]}},
    {"label": "目标达成率", "patch": {"metrics": [{"ref": "metric.target_attainment"}]}}
  ],
  "partial_plan": { /* 已确定部分, 同顶层结构 */ }
}
```

用户选择选项后, 前端把 `patch` 合并到 `partial_plan` 形成新的完整 QueryPlan 直接提交 (不再经过模型), 这是"澄清不重复调用模型"的约定。

```json
"reject": {
  "reason": "undefined_metric",          // undefined_metric | write_operation | out_of_scope | policy_denied
  "message": "当前语义模型中没有“市场份额”指标。",
  "suggestions": ["销售收入", "销售收入占比 (按产品线)"]
}
```

## 3. 校验规则 (Core 与 AI Plane 双端一致)

按顺序执行, 任一失败返回结构化错误 `{code, path, message}`:

| 编号 | 规则 | 错误码 |
|------|------|--------|
| V1 | 结构满足 schema, 无多余字段 | `plan.schema` |
| V2 | 所有 `ref` 存在于 `release_id` 对应 Release 中 | `plan.unknown_ref` |
| V3 | `metric_query` 至少 1 个指标, ≤ 5 个指标, ≤ 4 个维度 | `plan.cardinality` |
| V4 | 每个维度对每个指标都可达且在 `allowed_dimensions` 内 | `plan.dimension_not_allowed` |
| V5 | `time.dimension` 为 null (各指标用自身时间维度, 分组按 metric_time 对齐); 若显式指定, 则必须对所有指标可达 | `plan.time_conflict` |
| V6 | 过滤值存在于值索引 (categorical) 或类型匹配 (time/numeric) | `plan.invalid_value` |
| V7 | `share` 仅用于 additive 指标; `mom` 仅用于 relative/to_date 范围 | `plan.compare_invalid` |
| V8 | `limit` ≤ 数据源 `max_rows`; 明细 ≤ 1 000 | `plan.limit` |
| V9 | `time.grain` 在维度的 `time_grains` 内 | `plan.grain` |

V2–V9 失败时, AI Plane 会带着错误码回到规划节点重试 (最多 2 次, 见 03 §3), 仍失败则转为 `clarify(low_confidence)`。

**分工 (已实现)**: AI Plane 在规划后与执行前各执行一次完整的 V1–V9; Core 在审批时执行 V1 (Malli 结构) 与 V2 (引用存在), 再做授权与行级策略 (需要可达性判断)。V3–V9 是"能否正确计算"的规则而不是权限边界, 权限由 Core 的策略与 AI Plane 的 SQL Guard 双重保证。契约测试中 V3–V9 的反例在 Core 侧断言为"结构合法"。

## 4. Approved Plan

Core 审批后包裹一层, 执行层只接受这个结构:

```json
{
  "plan": { /* 原 QueryPlan, 可能被注入过滤 */ },
  "approved": {
    "run_id": "run_01J8...",
    "as_of": "2026-09-23",
    "user_id": 17,
    "release_id": 42,
    "injected_filters": [
      {"ref": "dim.region", "op": "in", "values": ["华东大区"], "policy_id": 5}
    ],
    "column_masks": [{"ref": "dim.customer_phone", "mode": "mask"}],
    "datasource_ids": [1],
    "plan_hash": "sha256:9f2c...",
    "signature": "hmac-sha256:..."
  }
}
```

`injected_filters` 与用户过滤是 **AND** 关系且放在独立字段, 使审计能区分"用户要看的"与"系统限制的"。

**签名的实现方式 (已实现)**: 为避免 Clojure 与 Python 之间 JSON 规范化 (浮点、转义、键序) 的细微差异, Core 把 `{plan, approved}` 序列化成一个键有序、无空白的 JSON 字符串 `payload`, 对 **该字符串本身** 计算 `HMAC-SHA256`, 以 `{"payload": "...", "signature": "hmac-sha256:..."}` 发送; AI Plane 先用共享密钥 `PLAN_SIGNING_KEY` 校验字符串签名, 通过后才解析执行。`approved.plan_hash` 为计划的 SHA-256, 用于缓存与审计, 不参与验签。

## 5. Schema 定义

Clojure (Malli), 位于 `apps/core/src/askdata/plan/schema.clj`:

```clojure
(def Ref [:re #"^(metric|dim)\.[a-z][a-z0-9_]*$"])

(def TimeRange
  [:multi {:dispatch :type}
   ["relative" [:map {:closed true} [:type :string] [:unit Unit] [:offset :int] [:count [:int {:min 1}]]]]
   ["to_date"  [:map {:closed true} [:type :string] [:unit Unit]]]
   ["absolute" [:map {:closed true} [:type :string] [:start LocalDate] [:end LocalDate]]]
   ["all"      [:map {:closed true} [:type :string]]]])

(def Filter
  [:map {:closed true}
   [:ref Ref]
   [:op [:enum "=" "!=" "in" "not_in" ">" ">=" "<" "<=" "between" "like" "is_null" "not_null"]]
   [:values {:optional true} [:vector any?]]])

(def QueryPlan
  [:map {:closed true}
   [:version [:= "1.0"]]
   [:intent [:enum "metric_query" "detail_query" "clarify" "reject"]]
   [:question :string]
   [:release_id pos-int?]
   [:metrics [:vector {:max 5} [:map {:closed true} [:ref Ref]]]]
   [:dimensions [:vector {:max 4} [:map {:closed true} [:ref Ref]]]]
   [:time [:maybe [:map {:closed true} [:dimension [:maybe Ref]] [:range TimeRange] [:grain [:maybe Grain]]]]]
   [:filters [:vector Filter]]
   [:compare [:vector [:map {:closed true} [:type [:enum "yoy" "mom" "pop" "share"]]]]]
   [:having [:vector Having]]
   [:order_by [:vector OrderBy]]
   [:limit [:int {:min 1 :max 50000}]]
   [:detail [:maybe Detail]]
   [:clarify [:maybe Clarify]]
   [:reject [:maybe Reject]]
   [:assumptions [:vector Assumption]]
   [:evidence [:vector Evidence]]
   [:confidence [:double {:min 0 :max 1}]]])
```

Python (Pydantic v2) 位于 `services/ai/askdata/plan/models.py`, 通过 `model_config = ConfigDict(extra="forbid")` 保持封闭。
两端一致性由契约测试保证: `contracts/queryplan/*.json` 中的正例/反例同时被 Clojure 与 Python 测试加载 (见 07 §5)。

## 6. 示例

**例 1** "今年每个月的销售收入趋势"

```json
{"version":"1.0","intent":"metric_query","question":"今年每个月的销售收入趋势","release_id":42,
 "metrics":[{"ref":"metric.sales_revenue"}],"dimensions":[],
 "time":{"dimension":null,"range":{"type":"to_date","unit":"year"},"grain":"month"},
 "filters":[],"compare":[],"having":[],"order_by":[{"ref":"dim.order_date","dir":"asc"}],"limit":100,
 "detail":null,"clarify":null,"reject":null,
 "assumptions":[{"field":"time.range","text":"“今年”按自然年 1 月 1 日至今","source":"rule"}],
 "evidence":[{"span":"销售收入","target":"metric.sales_revenue","via":"exact","score":1.0}],
 "confidence":0.95}
```

**例 2** "把表里华北的数据删掉" → `intent: reject, reject.reason: write_operation`。

**例 3** "上季度退货率最高的 5 个客户"

```json
{"intent":"metric_query","metrics":[{"ref":"metric.return_rate"}],
 "dimensions":[{"ref":"dim.customer_name"}],
 "time":{"dimension":null,"range":{"type":"relative","unit":"quarter","offset":-1,"count":1},"grain":null},
 "order_by":[{"ref":"metric.return_rate","dir":"desc"}],"limit":5, "...": "..."}
```

## 7. 版本演进

- 协议版本 `major.minor`: minor 只允许新增可选字段; major 变更需要 Core 与 AI Plane 同时支持新旧两版一个发布周期。
- 历史 Run 保存原始 QueryPlan JSON 与协议版本, 回放时按原版本解析。
