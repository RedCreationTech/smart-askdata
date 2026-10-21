# 详细设计文档索引

本目录是在 `docs/architecture/` 总体设计与 ADR 基础上展开的详细设计, 覆盖路线图 Phase 0–1 (MVP) 的全部交付, 并为 Phase 2–4 预留扩展点。
按 `roadmap.md` 开发规范, 每个功能都需要: 设计文档 / API 契约 / 数据模型 / 自动测试 / Demo 数据 / 验收案例。下表给出对应关系。

| # | 文档 | 内容 | 对应规范项 |
|---|------|------|-----------|
| 01 | [semantic-layer.md](01-semantic-layer.md) | 语义层对象模型: 数据集/关系/维度/指标/同义词/实体, 版本发布 | 设计文档, 数据模型 |
| 02 | [queryplan-protocol.md](02-queryplan-protocol.md) | QueryPlan 1.0 协议: 结构, 校验规则, 示例 | API 契约 (核心协议) |
| 03 | [query-pipeline.md](03-query-pipeline.md) | 从问题到答案的执行链, LangGraph 节点, SQL 编译, Policy Guard, 追溯 | 设计文档 |
| 04 | [data-model.md](04-data-model.md) + [`db/schema.sql`](../../db/schema.sql) | PostgreSQL 元数据库 DDL | 数据模型 |
| 05 | [api-contract.md](05-api-contract.md) | Core API (客户端) 与 AI Plane 内部 API, SSE 事件 | API 契约 |
| 06 | [frontend-design.md](06-frontend-design.md) | 信息架构, 页面, re-frame 状态, 组件 | 设计文档 |
| 07 | [demo-and-acceptance.md](07-demo-and-acceptance.md) + [`demo/`](../../demo/) | 示例药业 Demo 数据, 20 个标准验收问题与黄金 SQL, 评测方法 | Demo 数据, 验收案例, 自动测试 |
| 08 | [ui-prototype.md](08-ui-prototype.md) | 交互原型说明与链接 | 设计文档 |

新增架构决策见 `docs/architecture/adr.md` 的 ADR-006 ~ ADR-010。

## 术语

| 术语 | 含义 |
|------|------|
| Semantic Model | 语义模型, 描述"业务说法 → 数据口径"的全部对象 |
| Release | 语义模型的一次不可变发布快照, 查询永远基于某个 Release 执行 |
| QueryPlan | 模型输出的结构化查询意图, 只引用语义对象, 不含物理 SQL |
| Approved Plan | 经 Core 校验、授权并注入行级策略后的 QueryPlan |
| Run | 一次问数执行, 带完整追溯信息 (trace) |
| Core | Clojure 控制平面 (Core API) |
| AI Plane | Python AI/Data 平面 (FastAPI + LangGraph) |
