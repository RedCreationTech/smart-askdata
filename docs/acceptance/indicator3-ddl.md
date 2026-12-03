# 指标 3 验收记录：智能建表（自然语言 / 数据样本 → 逻辑结构 → 目标库 DDL）

- 验收日期：2026-10-27
- 环境：worktree 隔离环境 —— Core `127.0.0.1:3110`、AI Plane `127.0.0.1:8110`、达梦 DM8 `127.0.0.1:15236`
- 代码版本：`feat/zhizhi-engine`（worktree `wt-dm`）
- 证据包：`docs/acceptance/evidence/indicator3/ddl-browser.json` + `screenshots/01..05-*.png`
- 复跑命令：`node tools/e2e_ddl_browser.cjs --base http://localhost:3110`

## 1. 页面与入口

| 入口 | 位置 | 证据 |
|---|---|---|
| 独立页 | 左侧菜单「智能建表」→ 路由 `#/ddl` | `sidebar.entry` / `route.ddl` |
| 快捷入口 | 问数页右上「智能建表」按钮 → 跳 `#/ddl` | `ask.shortcut` / `ask.shortcut_navigates` |

两种入口都落到同一独立页；快捷入口做的是路由跳转（`page.url()` 变为 `http://localhost:3110/#/ddl`），
不是把控件塞进问数页，满足 grill 决策「独立页 + 问数页快捷入口」。

## 2. 端到端流程（真实浏览器，Playwright + Chromium）

2026-10-28 一次跑通 30 项断言，全部通过（`pass: 30, total: 30`），其中 5 项为本次新增的
「自然语言描述 → 大模型生成达梦 DDL」页面路径：

| 步骤 | 断言 | 结果 |
|---|---|---|
| 1 | 登录（admin/demo123） | 通过 |
| 2 | 左侧菜单「智能建表」存在且唯一 | 通过 |
| 3 | 点击后路由到 `#/ddl` | 通过 |
| 4 | 空态截图 | 通过 |
| 5 | 选择目标数据源「检验实验室·建表账号 (达梦) · 达梦 DM8」 | 通过 |
| 6 | 切到「自然语言描述」、输入需求描述与表名 `zz_nl_ddl_<时间戳>` | 通过 |
| 7 | 生成 10 条语句，卡片标注「大模型生成 (deepseek-chat)」 | 通过 |
| 8 | 目标方言为达梦，含 `CREATE TABLE` + `IDENTITY(1,1)` | 通过 |
| 9 | 守卫复查：生成语句无 `DROP/TRUNCATE/DELETE/ALTER` | 通过 |
| 10 | 自然语言草案截图 | 通过 |
| 11 | 切回样本模式，粘贴 CSV 样本 + 填表名 `zz_ui_ddl_<时间戳>` | 通过 |
| 12 | 生成建表语句成功，1 条语句 | 通过 |
| 13 | 标题显示目标方言「达梦 DM8 · 按样本推断」 | 通过 |
| 14 | 逻辑结构表 5 行（字段/类型/可空/主键/唯一/自增/注释） | 通过 |
| 15 | 类型推断符合预期（见 §3） | 通过 |
| 16-17 | 草案截图 + 预检（dry-run）标记「未执行」 | 通过 |
| 18 | 确认执行按钮在预检后启用 | 通过 |
| 19 | 二次确认弹层文案正确 | 通过 |
| 20 | 执行成功且回读校验通过 | 通过 |
| 21 | 回读明细：表名、字段数、类型一致性 | 通过 |
| 22-25 | 执行后截图 + 问数页快捷入口 + 跳转 | 通过 |
| 26-30 | 无 console 错误、无意外 HTTP 错误、无页面异常 | 通过 |

`http.no_unexpected_errors` 仅豁免登录前的 `/api/v1/me` 401 探测（预期行为）。

### 实际生成的达梦语句（2026-10-28 证据包原文）

自然语言模式（模型生成，节选）：

```sql
CREATE TABLE "zz_nl_ddl_20261028072701" (
  "id" bigint IDENTITY(1,1) NOT NULL,
  "batch_no" varchar(64) NOT NULL,
  "product_name" varchar(128) NOT NULL,
  "production_date" date NOT NULL,
  "yield_rate" decimal(10,4),
  "release_quantity" int,
  CONSTRAINT "pk_zz_nl_ddl_20261028072701" PRIMARY KEY ("id"),
  CONSTRAINT "uq_zz_nl_ddl_20261028072701_batch_no" UNIQUE ("batch_no")
)
COMMENT ON TABLE "zz_nl_ddl_20261028072701" IS '批次放行记录表'
```

样本模式（规则推断并真实执行）：

```sql
CREATE TABLE "zz_ui_ddl_20261028072657" (
  "batch_no" varchar(18) NOT NULL,
  "product_name" varchar(16) NOT NULL,
  "made_at" date NOT NULL,
  "yield_rate" decimal(7,4) NOT NULL,
  "qty" int NOT NULL
)
```

### 回读校验输出（2026-10-28 页面提示原文）

```
已执行 1 条语句 · 回读校验通过
耗时 741 ms
回读表: SYSDBA.zz_ui_ddl_20261028072657
字段 5/5 类型一致
```

## 3. 类型推断（按样本，不依赖模型）

样本为 3 行 CSV（中文 + 小数 + 整数 + 日期）：

| 列 | 推断类型 | 说明 |
|---|---|---|
| `batch_no` | `varchar(18)` | 文本列，长度 = 最大字面量长度 ×2（上限 255） |
| `product_name` | `varchar(16)` | 同上 |
| `made_at` | `date` | `YYYY-MM-DD` |
| `yield_rate` | `decimal(7,4)` | 小数，精度=整数位+小数位+2 |
| `qty` | `integer` | 整数 |

「按样本推断」路径完全不调用大模型（`ddl/ir.py: from_sample`），因此指标 3 的样本分支
在无 LLM key 的环境下也能稳定复现；自然语言分支才走 `ddl/author.py`（需 `DEEPSEEK_API_KEY`）。

### 3-A1 自然语言 → 五方言 DDL 的验收入口

`tools/e2e_ddl_nl.py` 覆盖 5 个目标库 × 3 条描述（学生表 / 采购订单 / 传感器读数，Neo4j 为节点约束），
逐条断言：方言识别正确、描述里的字段与关键类型齐全（金额 decimal、日期 date、时刻 timestamp）、
语句非空且方言标记正确（MySQL 必须 `ENGINE=InnoDB` 且自增带 `AUTO_INCREMENT`；金仓不得出现
`GENERATED ... AS IDENTITY` / `IDENTITY(`；达梦不得出现 `ENGINE`/反引号/`serial`；Neo4j 只能由
`CREATE CONSTRAINT` / `CREATE INDEX` 组成），并复查语句中无 `DROP/TRUNCATE/DELETE/ALTER`。

2026-10-28 运行结果：模型凭证注入 AI Plane 进程环境后复跑，**15/15 通过**（5 方言 × 3 条描述），
每条 1.1–1.9 s、均一次生成通过（`attempts=1`），证据
`docs/acceptance/evidence/indicator3/ddl-nl.json`（`ran_at` 2026-10-28 15:25，`total=15, passed=15`）。

**证据口径更正**：上述 15/15 仅为生成结果的字段和方言检查，不代表 15 条均已在目标库真实执行。
五库各一次的样本建表实跑是另一组测试，两组不能相互替代。

当前脚本支持在明确指定的验收靶库上，逐条生成、执行并回读。执行会创建带随机后缀的表、索引或约束，
不自动删除；必须先确认这些数据源是允许写入的隔离验收库。证据单独记录生成通过、执行回读通过、失败及未执行，
默认写入被 Git 忽略的 `tools/local/.run/ddl-nl-current.json`，不覆盖上述历史记录：

```bash
services/ai/.venv/bin/python tools/e2e_ddl_nl.py --base http://127.0.0.1:3000 --execute \
  --target postgresql=eam --target mysql=wms --target dameng=lims_ddl \
  --target kingbase=srm --target neo4j=trace
```

回读由平台连接目标数据库完成；如需第三方独立核对，还需另行保存各库客户端的查询结果。该脚本目前不自动修正执行失败的 DDL，失败会如实记录。

图库用例的判定口径：Neo4j 的 DDL 只含约束/索引、不承载属性类型，故对 Neo4j 只断言
"关键属性存在 + 唯一约束落在描述指定的键上 + 语句全为 `CREATE CONSTRAINT/INDEX`"，
不比对 IR 逻辑类型；SQL 四方言仍逐字段比对类型。

## 4. 守卫、权限与执行约束

| 约束 | 实现位置 | 验收表现 |
|---|---|---|
| 语句白名单 | `services/ai/askdata/ddl/guard.py` | 只放行 `CREATE TABLE` / `CREATE [UNIQUE] INDEX` / `COMMENT ON {TABLE\|COLUMN\|INDEX}`；`DROP`、`TRUNCATE`、`DELETE`、`ALTER` 全部拦截 |
| 单语句 | 编译期拆分 + 执行期校验 | 本次 1 条语句、1 次执行 |
| 默认 dry-run | 前端分两步：预检 → 确认执行 | 预检卡片显式标注「未执行」，且未预检前「确认执行」按钮为禁用 |
| 显式确认 | 前端 Popconfirm + 请求体 `confirm=true` | 弹层文案「在 检验实验室·建表账号 (达梦) 上真实执行? / 将执行 1 条语句建表 …, 不可回滚。」 |
| 回读校验 | `ddl/apply.py` 执行后回查元数据 | 表存在、字段数 5/5、类型一致 |
| 数据源口令 | AES-256-GCM 落库（AAD `datasource:<tenant>:<code>`） | 请求体只带数据源 `code`，口令不出 Core 进程、不上内部链路 |
| 内部端点鉴权 | `AI_PLANE_TOKEN` 常量时间比较 + 127.0.0.1 白名单 | 非白名单来源直接拒绝 |

产品链路刻意不提供 DROP；本次验收产生的 4 张临时表由运维脚本
`var/dm_load.clj`（`-Ddm.drop_like='zz_ui_ddl%'`）在验收后清理，避免把清理能力做成产品功能。

## 5. 截图索引

| 文件 | 内容 |
|---|---|
| `screenshots/01-ddl-empty.png` | 空态：目标数据源、模式切换（需求描述 / 数据样本）、空输入 |
| `screenshots/02-ddl-nl-draft.png` | 自然语言模式：需求描述 → 达梦 DDL，卡片标注「大模型生成 (deepseek-chat)」 |
| `screenshots/03-ddl-draft.png` | 样本模式草案：逻辑结构表 + 达梦 DDL + 守卫提示 + 预检入口 |
| `screenshots/04-ddl-preview.png` | 预检：目标方言、语句清单、「未执行」标记 |
| `screenshots/05-ddl-applied.png` | 执行后：回读校验通过提示 |
| `screenshots/06-ask-shortcut.png` | 问数页「智能建表」快捷入口 |

## 6. 本次验收发现并修复的问题

1. **antd `extra` 属性收不到组件**：Reagent 会把集合型属性转成普通 JS 数组，直接把 hiccup 向量传给
   antd 的 `ReactNode` 属性会让 React 把组件对象当子节点渲染，抛
   “Objects are not valid as a React child”。修法：用 `ui/el`（`r/as-element`）包一层。
   位置：`apps/core/src/cljs/hongchuang/askdata/views/ddl.cljs`。
2. **草案卡片不出现**：`(when-let [draft ...] [draft-card draft] [run-card ...])` 里 Clojure 的
   `(do a b)` 只返回 `b`，兄弟节点被静默丢弃。修法：改用 `[:<> ...]` fragment 并加 `^{:key ...}`。
3. **粘贴 CSV 的数值列被推成 varchar**：样本全为字符串，原类型推断只判 Python 类型。
   修法：`services/ai/askdata/ddl/ir.py` 增补字符串字面量再判（整数 / 小数 / 日期）。
4. **应用内浏览器页面卡在启动转圈**：应用内页面处于隐藏状态，React 的 rAF 调度被节流、始终不提交渲染；
   改用 headless Chromium（Playwright）跑真实浏览器走查。
