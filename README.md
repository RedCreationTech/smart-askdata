# 红创智能问数系统 (Smart AskData)

Enterprise Semantic Data Agent.

## 产品定位

红创智能问数系统不是传统 BI 报表系统, 而是在企业数据与业务人员之间增加一层可对话的数据智能能力。

核心能力:

- 自然语言问数
- 知识图谱驱动业务语义理解
- 向量知识库增强检索
- 多数据库实时查询
- SQL 安全编译与执行
- 自动分析与可追溯回答
- 企业知识持续学习

## 技术路线

### Frontend

- ClojureScript
- React
- Reagent
- re-frame
- shadow-cljs
- Ant Design React
- ECharts
- AntV G6
- Monaco Editor

### Backend Control Plane

- Clojure
- Ring
- Reitit
- Malli
- Integrant
- PostgreSQL

### AI/Data Plane

- Python
- FastAPI
- LangGraph
- SQLGlot
- DuckDB
- PyArrow

## 核心架构

```
用户问题
  |
  v
Semantic Agent
  |
  +-- Knowledge Graph
  |
  +-- Vector Knowledge Base
  |
  +-- Query Planner
  |
  v
SQL Compiler + Policy Guard
  |
  v
Database Connector
  |
  v
Enterprise Data Sources
```

## 开发原则

1. 模型负责理解, 程序负责执行。
2. 指标语义优先于 SQL 生成。
3. 所有答案必须可追溯。
4. 知识必须版本化管理。
5. 权限必须在查询执行前验证。

## 代码结构

- apps/core — Core 控制平面 + 前端 (kit-clj 模板; Clojure / ClojureScript)
- services/ai — AI/Data Plane (Python: 规划链、SQL 编译、Guard、执行)
- contracts — 两端共用的契约样例
- demo — 示例药业 Demo 数据与验收问题

## 一键运行与验收

**Windows 现场安装**请从 [Windows 源码安装与验收手册](tools/windows/README.md) 开始。克隆仓库后运行 PowerShell 安装入口，即可在本机构建应用、准备五库和 Qwen3.6。手册附有可直接交给 Windows 端 AI 的指令、断网启动方法和业务验收命令。

```bash
DEEPSEEK_API_KEY=<key> tools/local/up.sh   # Docker 容器 (元数据库 + 5 种方言靶实例) + Demo/靶实例数据 + 数据源登记 + 应用
tools/local/verify.sh --full               # 一键自检, 结论见 tools/local/.run/verify.json
```

### 内网 / 离线部署

- 大模型可指向内网 OpenAI-compatible 服务（`ASKDATA_LLM_BASE_URL`），不要求把治理数据发送到公网。
- 联邦查询首次使用的 DuckDB `postgres_scanner` / `mysql_scanner` 扩展应预置到只读目录，设置
  `ASKDATA_OFFLINE=1` 与 `ASKDATA_DUCKDB_EXTENSION_DIR=/opt/askdata/duckdb-extensions`。离线模式缺包会明确
  fail closed，不会运行时尝试出网下载。
- 第三方数据库连接器可作为 Python entry point `askdata.connectors` 安装，或通过
  `ASKDATA_CONNECTOR_MODULES=vendor.connector` 加载，无需修改平台连接器注册表。

`up.sh` 重复运行安全 (已有数据不覆盖), 验证平台的完整说明 (检查项、退出码、端口覆盖、大模型可选项) 见
[开发快速开始 · 交付验证平台](docs/development/getting-started.md#交付验证平台-一键起--一键自检)。

## 文档

- [现场操作手册](docs/user-guide/现场操作手册.md)（[Word 版本](docs/user-guide/智治引擎现场操作手册.docx)）：陌生数据库、文件、建表和跨源操作。
- [现场陌生数据验证方案](docs/acceptance/现场陌生数据验证方案.md)与[现场验证记录表](docs/acceptance/现场验证记录表.md)：独立基准、逐项判定及证据记录。
- docs/architecture/system-design.md
- docs/architecture/adr.md
- docs/development/roadmap.md
- docs/development/getting-started.md (开发快速开始: 数据库、AI Plane、Core REPL 驱动开发、前端)
- docs/design/README.md (详细设计: 语义层, QueryPlan 协议, 执行链, 数据模型, API 契约, 前端, Demo 与验收, 交互原型)
- db/schema.sql (元数据库 DDL)
- demo/ (示例药业 Demo 数据生成器, 语义模型, 20 个标准验收问题)
