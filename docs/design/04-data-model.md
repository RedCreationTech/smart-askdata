# 04 数据模型 (PostgreSQL 元数据库)

完整 DDL: [`db/schema.sql`](../../db/schema.sql) (已在 PostgreSQL 16 上验证可执行, 共 27 张表, schema `askdata`)。

## 1. 分区概览

```
┌─ 身份 ─────────────┐   ┌─ 数据源 ───────────────────┐
│ tenant             │   │ datasource                 │
│ app_user ─ user_role ─ role                         │
└────────────────────┘   │ schema_table ─ schema_column│
                         │ schema_scan (扫描记录)      │
                         └────────────────────────────┘
┌─ 语义层 (工作区) ─────────────────┐   ┌─ 发布 ───────────────────┐
│ sm_object (dataset/relationship/  │──>│ model_release (不可变)    │
│            dimension/metric/entity)│   │ tenant_active_release    │
│ sm_object_history                 │   └──────────────────────────┘
│ sm_term          sm_dimension_value│
└───────────────────────────────────┘
┌─ 权限 ─────────────────────────────┐   ┌─ 问数 ───────────────────────┐
│ datasource_grant  metric_grant     │   │ conversation ─ query_run ─ run_feedback │
│ row_policy        column_policy    │   └──────────────────────────────┘
└────────────────────────────────────┘
┌─ 知识库 ──────┐ ┌─ 评测 ────────────────────────┐ ┌─ 审计 ─────┐
│ kb_document   │ │ eval_case ─ eval_result ─ eval_run│ │ audit_log  │
│ kb_chunk      │ └───────────────────────────────┘ └────────────┘
```

## 2. 关键设计决策

### 2.1 语义对象用"单表 + JSONB 定义"

`sm_object(kind, ref, definition jsonb)` 而不是每种对象一张表。

- 理由: 语义对象结构会随 Phase 2/3 快速演进 (层级、累计指标、实体属性), 单表 + JSONB 避免频繁迁移; 结构约束由 Malli schema 在 Core 写入前校验, 数据库只保证 `ref` 唯一与生命周期字段。
- 代价: 对象间引用完整性不能用外键表达 → 由发布校验 (01 §4) 兜底, 且工作区允许暂时不一致。
- 检索: `label` 建 trigram 索引支持管理界面模糊搜索; 问数链路不查这张表, 只读 Release 快照。

### 2.2 Release 快照是问数链路的唯一数据来源

- 问数时 Core 与 AI Plane 都按 `release_id` 加载快照 (进程内 LRU 缓存, key = `release_id`, 不可变所以无失效问题)。
- `model_release` 有触发器禁止修改快照与删除; 回滚只修改 `tenant_active_release` 指针。
- `snapshot_hash` 用于 AI Plane 校验自己加载的快照与 Core 一致。

### 2.3 值索引独立于 Release

维度值随业务数据变化, 放在 `sm_dimension_value`, 按 `refreshed_at` 定时刷新 (Integrant 中的调度组件, 默认每日 02:00)。
`norm_value` + `pinyin` + trigram 支撑 03 §3 的 `link` 节点; 值索引同时推送到 AI Plane 内存中的 Aho-Corasick 自动机。

### 2.4 query_run 即 trace

一个表存完整追溯, 避免多表拼接:
- `plan_raw` vs `plan_approved` 区分模型输出与系统审批后计划;
- `result_preview` 仅存前 200 行, 完整结果不入库 (数据可能敏感且量大), 需要时凭 `plan_approved + as_of` 重放;
- `parent_run_id` 串起"澄清 → 选择 → 重跑""修改口径 → 重跑"链条。

数据量估算: 1 000 活跃用户 × 20 问/天 × 平均 30 KB ≈ 600 MB/天。`query_run` 按月做声明式分区 (Phase 4), `result_preview` 90 天后置空。

### 2.5 权限模型

| 层级 | 表 | 说明 |
|------|----|------|
| 功能 | `role.permissions` | 能否问数、建模、发布、管理数据源 |
| 数据源 | `datasource_grant` | 角色可访问的数据源 |
| 指标 | `metric_grant` | allow/deny, 支持 `tag:` 选择器; deny 优先 |
| 行 | `row_policy` | 维度过滤模板, 变量取自 `app_user.attributes` |
| 列 | `column_policy` | 维度 allow/mask/deny |
| 资料 | `kb_document.roles` | 知识库资料的可见角色 (空 = 所有能问数的用户); 问数时只检索可见的资料 |

行级策略示例: `{dim_ref: "dim.region", op: "in", value_expr: "${user.regions}"}`, 对 `analyst` 角色启用、对 `admin` 豁免。用户 `attributes = {"regions": ["华东大区"]}`。

### 2.6 审计只追加

`audit_log` 触发器禁止 UPDATE/DELETE; 生产环境另以只插入权限的数据库账号写入, 并定期归档到对象存储。必审计动作: 登录, 问数 (ask), 计划被拒 (plan.deny), SQL 执行, Guard 违规, 语义发布/回滚, 数据源与权限变更, 结果导出。

### 2.7 向量检索表 (派生数据, 可选)

`askdata.vec_embedding (model, text_hash, text, embedding vector)` 按 “模型 + 文本” 缓存向量 (语义对象与知识库片段共用), `askdata.vec_doc (release_id, model, kind, ref, vals, text, source, text_hash)` 记录每个 Release 需要检索的文本 (指标/维度名称与同义词、维度值)。
- 只有元数据库装了 pgvector 扩展时才使用, 由 AI Plane 在加载 Release 时建表并同步 (`CREATE TABLE IF NOT EXISTS`, DDL 见 `db/vector.sql`); 没有扩展时 AI Plane 退回内存索引, 功能不变。
- 这是 “AI Plane 对元数据库只读” 的唯一例外: 两张表都是可随时删除重建的派生缓存, 不含业务事实, 生产环境只对 AI Plane 账号授予这两张表的写权限。
- 发布新版本时只需计算新增文本的向量 (同一文本跨版本复用), demo 模型约 660 条文本, 首次计算约 1 秒 (CPU)。

### 2.8 知识库 (业务资料)

- `kb_document` 一份资料一行: 原文件放在 `content` (bytea, ≤ 20 MB, 列表查询不取这一列), 以便重新解析与下载; `checksum` (sha256) 防止重复上传。
  状态 `pending` (排队/解析中) → `parsed` (建索引中) → `indexed` (可检索) / `failed` (`error` 记录原因)。
- `kb_chunk` 是解析结果 (Core 写入, AI Plane 解析), 重新解析时在一个事务里整体替换; `metadata.location` 是给人看的位置
  (“第 3 页”“二、销售类指标 > 2.1 销售收入”“工作表“客户分级”第 2–4 行”“第 4 张幻灯片「标题」”)。
- 片段的向量不单独存: AI Plane 按 (模型, 文本哈希) 缓存在 `vec_embedding` (§2.7), 与语义对象的向量共用; 这仍是可随时重建的派生数据。
- 可见范围 `roles` 由 Core 在问数时换算成文档 id 列表传给 AI Plane (`kb-visible-ids`), AI Plane 只在这些文档里检索。
- 删除资料直接删行 (片段级联删除), 并通知 AI Plane 从内存索引移除; 审计 `kb.upload / kb.update / kb.reprocess / kb.delete`,
  问数时按资料回答记 `kb.answer` (引用的文档与片段 id), 采纳口径建议记 `kb.suggestions.apply`。

## 3. 迁移与环境

- 迁移工具: Migratus (kit `:kit/sql` 模块), 文件在 `apps/core/resources/migrations/`, 基线为 `20260923000001-baseline.up.sql` (由 `db/schema.sql` 按语句拆分, 以 `--;;` 分隔), 系统启动时自动迁移。
- 连接串使用 `currentSchema=askdata,public`: 迁移表 `schema_migrations` 落在 public, 业务表在 askdata。
- 后续迁移: `20260923000002-datasource-delete` — `query_run.datasource_id` 改为 `ON DELETE SET NULL`, 允许删除不再使用的数据源而保留问数记录 (SQL 文本与计划仍可追溯)。
  `20260923000003-eval` — 评测: `eval_case` 加 `title` / `history` (多轮前序问题) / `compare` (结果比对规则) / `updated_at`, `eval_run` 加 `notes`, `eval_result` 加 `actual` (实际输出, 失败时展开对比) / `duration_ms` / `finished_at`。`db/schema.sql` 已同步为迁移后的结构。
  `20260923000004-release-activation` — `model_release` 加 `activated_at` (第一次被激活的时间)。发布前评测先生成不激活的 **候选版本** (`activated_at` 为空), 评测后再激活; 已有版本按发布时间回填。版本列表附带每个版本最近一次评测 (`eval_run.release_id`)。
  `20260925000001-kb` — 知识库: `kb_document` 加原文件 `content` (bytea)、`file_name`、`size_bytes`、可见角色 `roles`、`tags`、
  片段数/字数/页数、`error`、`warnings`、`updated_at`、`indexed_at`; `query_run` 加 `doc_answer` (按资料回答的回答与出处, 或拒答时附的相关资料);
  admin 与 modeler 角色加 `kb.manage` 权限。见 §2.8。
  `20260924000001-schema-scan` — `schema_scan`: 扫描改为后台任务, 每次扫描一条记录 (状态 running/succeeded/failed、摘要、与上次扫描相比的表结构变化 `changes`、受影响的语义对象 `impacts`、错误)。部分唯一索引 `schema_scan_running_uq (datasource_id) WHERE status='running'` 保证同一数据源同时只有一个扫描在跑; 发起新扫描前先把超过 30 分钟仍在 running 的记录置为 failed (服务重启等原因中断的)。删除数据源时级联删除。
- 列级策略 `column_policy (role_id 可空 = 所有角色, dim_ref, mode allow/mask/deny)`: 同一 (角色, 维度) 一条 (role_id 为空时由 Core 按 `IS NOT DISTINCT FROM` 查重)。维度定义可带 `sensitive: none|mask|deny` 作为对所有人的默认。
- 评测产生的问答与真实问答同样写 `query_run` 与审计 (以用例的提问人身份), 审计 `ask` 明细带 `eval_run` / `eval_case`, 问数运营据此排除。
- 数据源密码: `secret_ciphertext` = `nonce(12) ‖ 密文 ‖ tag` (AES-256-GCM), AAD = `datasource:<tenant_id>:<code>` (密文不能挪到别的数据源记录上用); 主密钥 `ASKDATA_MASTER_KEY` (base64 32 字节) 来自环境变量 / KMS, Core 加密、AI Plane 解密, 两端互通由 `contracts/secrets/datasource_secret.json` 保证; 从不在 API 响应中返回。
- 新登记的数据源自动授权给 admin 与 modeler 角色 (`datasource_grant`), 业务角色需单独授权。扫描结果存 `schema_table` / `schema_column` (profile 为 JSON: 空值率、样本内去重数、样本值、外键来源 declared/inferred), 重新扫描整体替换; 替换前先与上次的结构对比, 变化与受影响的语义对象记在 `schema_scan` (语义对象本身不自动修改, ADR-018)。
- AI Plane 对元数据库 **只读** (独立账号), 只需读取 `model_release`, `sm_dimension_value`, `datasource`; 所有写入经 Core。AI Plane 需要连接业务库, 因此同样具备 KMS 解密权限; 前端与 Core 的 API 层从不接触明文密码。
- DuckDB 不持久化任何元数据 (ADR-005), 只作为 AI Plane 的进程内计算引擎。
