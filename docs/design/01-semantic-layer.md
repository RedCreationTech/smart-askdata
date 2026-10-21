# 01 语义层设计 (Semantic Layer)

> 对应原则: "指标语义优先于 SQL 生成" (ADR-002), "知识必须版本化管理"。

## 1. 目标

语义层是模型与数据库之间唯一的"业务词典"。模型只能看到并引用语义对象; 物理表、列、JOIN 路径、口径过滤条件全部由语义层声明, 由确定性程序编译成 SQL。

语义层要回答三个问题:

1. **说的是什么**: "销售额""回款""感冒药""华东" 分别指向哪个指标/维度/维度值 (同义词与值索引)。
2. **怎么算**: 指标的聚合方式、过滤口径、分子分母、时间字段 (指标定义)。
3. **从哪取、怎么连**: 数据集落在哪个数据源的哪张表, 数据集之间如何 JOIN (数据集与关系)。

## 2. 对象模型总览

```
DataSource 1──* Dataset *──* Relationship
                  │
                  ├──* Dimension ──* DimensionValue (值索引)
                  └──* Measure
Metric ──(引用)── Measure / Metric          (原子 / 比率 / 派生)
Term  ──(指向)── Metric | Dimension | DimensionValue | Entity   (同义词)
Entity ──(映射)── Dataset + 主键 Dimension                      (Phase 2, 知识图谱节点)
Release = 以上所有对象在某一时刻的不可变快照
```

每个对象都有全局唯一的 **引用名 (ref)**, 形如 `<类型>.<snake_name>`:

| 类型 | 前缀 | 示例 |
|------|------|------|
| 数据集 | `ds.` | `ds.sales_line` |
| 维度 | `dim.` | `dim.region`, `dim.order_date` |
| 度量 (数据集内部聚合单元) | `ms.` | `ms.sales_line.amount_excl_tax` |
| 指标 | `metric.` | `metric.sales_revenue` |
| 实体 | `entity.` | `entity.customer` |
| 同义词 | 无 (term 是标签, 不是可引用对象) | `"销售额" → metric.sales_revenue` |

`ref` 一经发布不可改名 (改名 = 新建 + 旧对象标记 deprecated), 保证历史 Run 可回放。

## 3. 各对象定义

### 3.1 DataSource 数据源

| 字段 | 说明 |
|------|------|
| `type` | `postgresql` / `mysql` (MVP); 预留 `oracle` `sqlserver` `clickhouse` `duckdb_file` |
| `conn` | host/port/database/user, 密码经 KMS/主密钥加密存储, 永不回传前端 |
| `readonly_verified` | 连接测试时校验账号无写权限 (见 03 §6) |
| `max_rows` / `timeout_ms` | 单次查询上限, 默认 50 000 行 / 30 s |

### 3.2 Dataset 数据集

逻辑表。可以是物理表, 也可以是一个受控 SQL 视图 (由数据管理员编写, 发布前经 AST 检查为只读 SELECT)。

```json
{
  "ref": "ds.sales_line",
  "label": "销售订单明细",
  "datasource": "erp",
  "source": {"kind": "table", "schema": "public", "table": "sales_order_line"},
  "primary_key": ["line_id"],
  "grain": "每行 = 一个订单中的一个产品",
  "default_time_dimension": "dim.order_date",
  "base_filters": [],
  "description": "ERP 销售订单行, 含已取消订单, 指标口径中自行过滤"
}
```

`source.kind = "sql"` 时 `source.sql` 为视图 SQL; 编译时作为子查询 `(<sql>) AS ds_x` 内联。

### 3.3 Relationship 关系

```json
{
  "from": "ds.sales_line", "to": "ds.sales_order",
  "on": [["order_id", "order_id"]],
  "cardinality": "many_to_one",
  "join_type": "inner"
}
```

规则:

- 编译器只沿 `many_to_one` / `one_to_one` 方向自动 JOIN, 保证不放大度量 (避免 fan-out)。
- 需要跨越 `one_to_many` 时 (例如"有退货的订单的销售额"), 编译器对子侧先聚合再 JOIN (pre-aggregation), 不允许直接 JOIN。
- 两个数据集之间存在多条路径时, 必须在关系上标注 `role` (如 `ship_to_customer` / `bill_to_customer`), 维度通过 `via` 指定路径, 否则发布校验失败。
- 跨数据源关系 (`erp.product` ↔ `mes.production_batch`) 允许声明, 执行走 DuckDB 归并 (Phase 1 不启用, 见 03 §7)。

### 3.4 Dimension 维度

```json
{
  "ref": "dim.region",
  "label": "大区",
  "dataset": "ds.region",
  "expr": "region_name",
  "type": "categorical",
  "value_index": true,
  "hierarchy": {"name": "geo", "level": 1, "child": "dim.province"}
}
```

| 字段 | 说明 |
|------|------|
| `type` | `categorical` / `time` / `numeric` / `boolean` / `geo` |
| `expr` | 数据集内的列或 SQL 表达式 (受限语法, 见 §5) |
| `time_grains` | 仅 `time` 类型: 支持的粒度 `day/week/month/quarter/year` |
| `value_index` | 是否把去重值纳入值索引 (基数 ≤ 5 000 才允许) |
| `value_labels` | 存储值 → 展示值映射, 如 `{"completed": "已完成"}`。过滤条件一律使用 **存储值**, 展示值只用于结果展示与值链接 (值索引同时收录两者) |
| `sensitive` | `none` / `mask` / `deny`, 与列级策略联动 |

维度挂在某个数据集上, 但可以被任何能通过关系到达该数据集的指标使用。

### 3.5 Measure 度量 与 Metric 指标

**Measure** 是数据集内的原子聚合 (`sum(amount_excl_tax)`), 不直接暴露给模型。
**Metric** 是业务指标, 是模型唯一能引用的"数"。三种类型:

| 类型 | 定义方式 | 示例 |
|------|----------|------|
| `simple` | 一个 measure + 口径过滤 | 销售收入 = sum(不含税金额) where 订单状态 = 已完成 |
| `ratio` | 分子指标 / 分母指标, 各自独立聚合后相除 | 退货率 = 退货金额 / 销售收入 |
| `derived` | 其他指标的算术表达式 | 毛利 = 销售收入 − 销售成本 |

```json
{
  "ref": "metric.sales_revenue",
  "label": "销售收入",
  "type": "simple",
  "measure": {"dataset": "ds.sales_line", "agg": "sum", "expr": "amount_excl_tax"},
  "filters": [{"ref": "dim.order_status", "op": "in", "values": ["completed"]}],
  "time_dimension": "dim.order_date",
  "allowed_dimensions": "reachable",
  "format": {"unit": "元", "scale": "auto", "decimals": 2},
  "additivity": "additive",
  "owner": "财务部",
  "definition_text": "已完成订单的不含税销售金额, 不扣减退货。",
  "tags": ["销售"]
}
```

```json
{
  "ref": "metric.return_rate",
  "label": "退货率",
  "type": "ratio",
  "numerator": "metric.return_amount",
  "denominator": "metric.sales_revenue",
  "format": {"unit": "%", "decimals": 1},
  "additivity": "non_additive"
}
```

关键字段:

- `additivity`: `additive` / `semi_additive` (如库存, 时间上不可加, 需指定 `time_agg: last`) / `non_additive` (比率)。编译器据此决定同比、占比、小计的算法。
- `allowed_dimensions`: `"reachable"` (所有可达维度) 或显式白名单, 用于屏蔽无意义组合 (如"按批次看销售收入")。
- `time_dimension`: 该指标按哪个时间字段过滤。时间过滤只能落在指标自己的时间维度上, 这是避免"按下单日还是发货日"口径歧义的关键。一个问题涉及多个时间维度不同的指标时 (如退货率 = 按退货日的退货金额 ÷ 按下单日的销售收入), 每个指标按自己的时间维度套用同一时间范围; 需要按时间分组时使用虚拟维度 **metric_time** (即"各指标各自的时间维度"), 编译器在合并各 CTE 时以 metric_time 对齐。
- `definition_text`: 人类可读口径, 原样展示在答案的"口径说明"里。

### 3.6 Term 同义词

```json
{"text": "营收", "target": "metric.sales_revenue", "kind": "synonym", "weight": 1.0}
{"text": "感冒药", "target": {"dim": "dim.product_category", "values": ["感冒类"]}, "kind": "value_alias"}
{"text": "药店", "target": {"dim": "dim.customer_type", "values": ["连锁药店", "单体药店"]}, "kind": "value_alias"}
{"text": "业绩", "target": ["metric.sales_revenue", "metric.target_attainment"], "kind": "ambiguous"}
```

- `ambiguous` 类型的 term 会强制触发澄清 (见 03 §4), 这是把"企业黑话"交给人而不是交给模型猜的机制。
- Term 来源: 人工维护 / 从文档抽取 (Phase 3) / 用户反馈纠正 (Phase 3), 后两者必须经审核后才进入 Release。

### 3.7 DimensionValue 值索引

对 `value_index = true` 的维度, 定时 (默认每日) 执行 `SELECT DISTINCT expr` 构建值索引, 存 PostgreSQL 并同步到检索层 (精确 + 拼音 + 向量)。
用途: 把问题中的 "华东" "三甲" "999感冒灵" 链接到 `dim.region = '华东大区'` 等具体过滤条件。值索引不进入 Release 快照 (数据会变), 但记录构建时间。

### 3.8 Entity 实体 (Phase 2)

业务实体 = 知识图谱中的节点类型, 把多个维度组织到一个业务对象下:

```json
{
  "ref": "entity.customer", "label": "客户",
  "dataset": "ds.customer", "key": "dim.customer_id", "name_dim": "dim.customer_name",
  "attributes": ["dim.customer_type", "dim.hospital_level", "dim.city"],
  "related": [{"entity": "entity.region", "rel": "属于"}, {"entity": "entity.sales_rep", "rel": "由...负责"}]
}
```

知识图谱 = 语义对象 (实体、指标、维度、数据集) 作为节点 + 结构关系 (属于/计算自/可按...分析/同义) + 业务关系 (文档中抽取)。MVP 阶段图谱由语义对象自动生成, 只读展示; Phase 2 开放编辑与业务关系。

## 4. 生命周期与版本

```
draft ──(校验通过)──> ready ──(发布)──> 进入 Release N
                                        │
            任何修改都在 draft 副本上进行 ──┘
```

- 所有语义对象编辑都只改工作区 (workspace) 中的草稿。
- **发布** = 对工作区做全量校验 → 生成不可变快照 `model_release` (JSONB) → 原子切换 `active_release_id`。
- **回滚** = 把 `active_release_id` 指回任一历史 Release, 不修改任何数据。
- 每个 Run 记录其使用的 `release_id`; 回放历史问题时使用当时的 Release, 保证"同一问题、同一口径、同一答案"。
- 发布时自动对 20 个验收问题 (以及租户自定义回归集) 跑一次评测, 通过率下降时阻止发布 (可由管理员强制)。MVP 阶段评测为手动触发, Phase 2 起作为发布门禁。

### 从 Schema 生成草稿 (`/semantic/bootstrap`, 2026-09)

建模的起点通常是一批表。选表后按确定性规则生成草稿 (不调用模型, 结果可预期), 建模师再逐项调整:

| 扫描结果 | 生成 |
|----------|------|
| 表 | 数据集 `ds.<表名>` (冲突时 `ds.<数据源>_<表名>`); 标签用表注释, 没有注释用表名; 主键来自扫描结果; 默认时间维度取第一个时间列; 明细字段取前 6 个维度 |
| 日期/时间列 | 时间维度 (日/周/月/季/年) |
| 文本/枚举列 | 分类维度; 样本内去重数 ≤ 200 时开启值索引 |
| 布尔列 | 布尔维度 |
| 外键 (声明的, 或按 `<表>_id` 命名推断的) | 指向同批选中的表或已建模的同一张表时生成多对一关系; 推断的在结果里提示确认 |
| 数值列 (非主外键) | 不生成对象, 作为 **度量候选** 返回 —— 指标需要业务口径 (聚合、过滤、时间维度), 由建模师从候选开始定义 |

维度 ref 冲突时依次改用 `dim.<表名>_<列名>`、`dim.<数据源>_<列名>`。同一数据源下已建模的表跳过 (关系仍会连过去); 以前生成后又废弃的对象沿用原 ref 恢复为草稿, 保证 ref 稳定、修改历史连续。

**中文名称建议 (大模型, 2026-09)**: 表和字段没有数据库注释时, 生成的数据集与维度只能用英文表名、列名作名称。“补全中文名称” 把名称不含汉字的数据集/维度连同上下文 (表名、列名、所在表的名称、列类型、列注释、最多 5 个样本值) 交给大模型 (AI Plane `/internal/v1/labels/suggest`, 每批 40 个、最多 4 批并行), 要求给出 2–10 字的业务名称, 看不出含义时返回 null 不硬猜; 不含汉字或过长的丢弃, 只去掉 “字段”“信息表/明细表…的表” 这类明确的技术后缀 (“销售代表” 不能变成 “销售代”)。建议只返回给界面, 建模师在对话框里逐个检查、修改或取消勾选后才批量写回工作区草稿 (记修改历史与审计 `semantic.labels`), 发布后生效。入口: 数据集与关系页 (全部英文名称) 与生成草稿的结果对话框 (只看本次生成的对象)。没有配置大模型时提示不可用, 可手工改名。

### 发布校验清单

1. 所有 `ref` 唯一, 引用对象均存在。
2. 关系图中不存在无 `role` 标注的多路径。
3. 每个指标的 measure 表达式、过滤条件均能编译为合法 SQL (对每个数据源方言各编译一次)。
4. 每个指标至少对其 `time_dimension` 和一个可达维度试编译, 并在数据源上 `EXPLAIN` 通过。
5. `ratio` / `derived` 指标无循环引用。
6. `sensitive = deny` 的维度不在任何指标的 `allowed_dimensions` 白名单中。
7. 关系的两端在同一个数据源 (跨库无法在一条 SQL 里关联; 已实现为 Core 本地校验 `model.cross_datasource`, 关系图上同样标红)。

## 5. 表达式语法约束

维度 `expr`、度量 `expr`、视图 SQL 统一用 SQLGlot 解析, 只允许:

- 当前数据集的列引用;
- 算术/比较/逻辑运算, `CASE WHEN`, `COALESCE`, `CAST`;
- 白名单函数: 日期截断/提取、字符串拼接/截取、`ROUND` `ABS` 等 (按方言维护映射);
- 禁止: 子查询 (视图 SQL 除外)、窗口函数、任何非确定或有副作用函数 (`now()` 除外, 仅用于时间计算)。

表达式以 ANSI 形式存储, 编译时由 SQLGlot 转写到目标方言。

## 6. MVP 范围

| 能力 | Phase 1 | Phase 2 |
|------|---------|---------|
| 数据源、Schema 解析 | ✔ | |
| 数据集 (表) / 关系 | ✔ | 数据集 (SQL 视图) |
| 维度、值索引 | ✔ | 层级下钻 |
| 指标 simple / ratio / derived | ✔ | semi_additive, 累计指标 |
| 同义词 | synonym / value_alias / ambiguous (手工维护) | 批量导入 ✔, 文档抽取 ✔ (§7.3) |
| 实体 / 知识图谱 | 自动生成只读 | 编辑, 业务关系 |
| 发布 / 回滚 | ✔ | 发布前评测门禁 |

## 7. 知识库 (业务资料) 与语义层 (2026-09)

语义层是 **结构化、可执行** 的口径: 问数时只有它决定查什么、怎么算。企业里还有大量 **非结构化** 的业务知识 ——
指标口径手册、制度文件、培训材料、客户分级规则表 —— 其中一部分是 “怎么算 / 有什么规定” 的答案, 另一部分是语义层还没收录的说法与口径。
知识库把这些资料接进来, 但**不让资料直接参与查数** (ADR-019):

| 用途 | 做法 | 谁决定 |
|------|------|--------|
| 回答知识类问题 | 问数时检索用户可见的资料, 大模型只依据检索到的片段作答并标注出处 (§7.2, 03 §11) | 系统按规则判断何时按资料回答 |
| 补充语义层 | 从资料中提取同义词、指标口径说明、指标候选 (§7.3) | 建模师逐条确认后写入工作区, 发布后生效 |

### 7.1 资料

- 格式: PDF (有文字层; 扫描件暂不支持文字识别)、Word (.docx)、Excel (.xlsx / .csv)、PowerPoint (.pptx)、TXT、Markdown; 单个 ≤ 20 MB。
  旧版 Office 格式 (.doc/.xls/.ppt) 需另存为新格式。
- 解析与切分 (AI Plane `askdata.kb.parse`): 片段不跨越位置 —— PDF 按页 (去掉每页重复的页眉页脚与页码)、Word/Markdown 按章节 (标题路径作为位置)、
  Excel 按工作表 (每行写成 “列名：值；…”, 位置记行号范围)、PPT 按幻灯片 (含表格与备注); 目标约 450 字, 超过 650 字按句子切开。
  每个片段带 **位置** (第 3 页 / “二、销售类指标 > 2.1 销售收入” / 工作表“客户分级”第 2–4 行 / 第 4 张幻灯片「标题」), 回答时用来标出处。
- 可见范围: 按角色; 不设 = 所有能问数的用户。问数时只在用户可见的资料里检索 (Core 决定, 与数据权限同一信任边界)。
- 状态: 解析中 → 建索引中 → 可用 / 失败 (记录原因, 可重新解析)。同一文件 (内容相同) 不重复上传。

### 7.2 按资料回答

- 知识类问法 (“回款率怎么算”“一线城市住宿标准是多少”“有什么规定”) 且资料中有相关片段 → 按资料回答;
  问到的指标在语义层里有口径说明时, 口径说明也作为一条资料 (出处标 “语义模型”)。
- 语义层里没有对应指标 (规划拒答或澄清 “找不到指标”), 问法又不是明显的数据问题 → 资料中有答案时按资料回答;
  明显要数据 (“今年的回款率是多少”) 时照常拒答, 附上资料中的相关内容 (如回款率的定义)。
- 数据问题不受资料影响。完整的判断规则、检索打分与防编造措施见 03 §11。

### 7.3 从资料提取口径建议

建模师选中资料后, 大模型对照工作区的指标与维度 (名称、已有同义词、口径说明) 阅读片段, 给出三类建议, 每条带出处 (片段位置与原文):

| 类型 | 例子 | 采纳后 |
|------|------|--------|
| 同义词 | “营业收入”“开票收入” → 销售收入 | 写入同义词 (来源 “文档”), 发布后问数可直接命中 |
| 指标口径说明 | 毛利: “标准成本每年 1 月更新, 不含销售与管理费用” | 更新工作区指标的 `definition_text` (留修改历史) |
| 指标候选 | 回款率、应收账款周转天数 (语义层还没有) | 不自动建; “新建指标” 带着名称与口径说明进入编辑器, 由建模师选数据集、写表达式 |

校验: 同义词的说法与候选指标的名称必须在所引片段的原文里出现 (不接受模型编造的说法); 已有的词条不再建议;
与其他对象的名称或同义词冲突的标 “冲突” 且不能采纳 (与同义词页的校验一致, §3.6)。没有配置大模型时不可用。

### 7.4 边界

- 资料不改变任何数据口径: 查数只认发布的语义模型; 资料里的公式要成为可查询的指标, 必须由建模师建模并发布。
- 资料与语义模型的口径说明不一致时, 回答如实列出两者 (模型被要求 “资料之间有出入时如实说明”), 提示建模师以提取建议的方式更新口径说明。
- 资料内容会发给大模型 (检索到的片段、提取建议时的全文片段); 部署时需确认模型服务的数据合规 (可用私有部署模型), 敏感资料可限定可见范围。

