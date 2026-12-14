# 开发快速开始

## 仓库结构

```
apps/core/          Core 控制平面 + 前端 (kit-clj 模板生成; Clojure + ClojureScript)
  src/clj/          Core: 认证, 审批/策略/签名, 问数编排, SSE, HugSQL
  src/cljs/         前端: re-frame + Reagent 2 (React 19) + ECharts
  resources/        system.edn (integrant), migrations/, sql/queries.sql, html/, public/css/
  test/clj, test/cljs
services/ai/        AI/Data Plane (Python): 规划链 (规则 + 大模型 + LangGraph), 编译器 (SQLGlot), Guard, 执行, 叙述
contracts/          Core 与 AI Plane 共用的契约样例 (QueryPlan 正反例, 时间解析用例)
demo/               示例药业 Demo 数据生成器, 语义模型, 验收问题
db/schema.sql       元数据库基线 (与 apps/core/resources/migrations 一致)
tools/nrepl_eval.py 终端里的极简 nREPL 客户端
```

## 依赖

JDK 21+, Clojure CLI, Node 20+, Python 3.10+, PostgreSQL 15+ (元数据库 + Demo ERP), MySQL 8 (Demo MES)。

## 0. 一键在本机运行 (先看效果)

需要: JDK 17+ (推荐 21)、Clojure CLI、Node 18+、Python 3.10+、Docker (OrbStack 或 Docker Desktop, 已启动)。

```bash
tools/local/up.sh                                # 首次约 10–20 分钟 (下载 Docker 镜像、Maven / npm / pip 依赖、向量模型), 之后约 1 分钟
DEEPSEEK_API_KEY=sk-... tools/local/up.sh        # 可选: 启用大模型; key 只放在进程环境变量里, 不写入任何文件
tools/local/down.sh                              # 停止 (数据保留);  --keep-db 只停应用;  --purge 连数据库一起删除
```

macOS 上也可以在访达里双击 `tools/local/start.command` / `stop.command` (在 “终端” 里运行上面两个脚本)。

脚本依次: 检查环境 → 生成 Demo 数据 → 用 Docker 启动 PostgreSQL 16 + pgvector (127.0.0.1:55432) 与 MySQL 8.4 (127.0.0.1:53306),
建库、导入 Demo ERP / MES 数据、建只读账号 `askdata_ro` → 建 `services/ai/.venv` 并安装依赖 → 启动 AI Plane (127.0.0.1:8100) →
编译前端 → 启动 Core (http://localhost:3000, 进程内 nREPL 127.0.0.1:7001), 导入 Demo 语义模型与账号 → 打开浏览器。重复运行是安全的 (已有的数据不覆盖)。

- 端口被占用时换一个: `CORE_PORT=3001 AI_PORT=8101 tools/local/up.sh` (全部可调项见 `tools/local/env.sh`)。
- 不用 Docker: `USE_DOCKER=0 PG_PORT=5432 PG_SUPER_PASSWORD=... MYSQL_PORT=3306 MYSQL_ROOT_PASSWORD=... tools/local/up.sh` 使用本机已有的 PostgreSQL / MySQL (需要 psql / mysql 客户端; 没有 pgvector 时向量改用内存索引)。
- 原演示环境的 MariaDB 卷 `askdata-local_mysqldata` 不会被 MySQL 复用或删除。新 MySQL 使用 `askdata-local_mysql8data` 并重新导入 Demo 数据；旧卷中自行添加的数据不会自动迁移，需先备份并通过 SQL 导出/导入迁移。
- 访问不了 Hugging Face 时自动用 hf-mirror.com 下载向量模型; 向量模型装不上 (如较旧的 macOS 没有 onnxruntime) 时自动关闭向量召回, 其余功能不受影响。
- 日志在 `tools/local/.run/` (core.log、ai.log、cljs.log)。拉取镜像失败时, 在 OrbStack / Docker Desktop 里配置镜像加速后重试。
- 本机可在 `tools/local/.run/llm.env` 保存 `export DEEPSEEK_API_KEY='…'`，启动脚本会读取该文件；该目录被 Git 忽略，建议设置文件权限为 `600`。命令行显式传入的大模型配置优先。
- 这是开发模式 (dev 配置、默认密钥), 只监听 127.0.0.1, 不要直接用于生产。

### 交付验证平台: 一键起 + 一键自检

验证机只需要 Docker (OrbStack / Docker Desktop, 已启动)、JDK 17+、Clojure CLI、Node 18+、Python 3.10+:

```bash
DEEPSEEK_API_KEY=<key> tools/local/up.sh   # 起全部容器 → 灌 Demo 与靶实例数据 → 登记数据源 → 整个系统就绪
tools/local/verify.sh                      # smoke (~1 分钟): Core/AI 健康 + 数据源连通 + YAML/XML 确定性解析
tools/local/verify.sh --full               # 加: AI 测试套件、跨源联合查询、图挖掘、五方言建表实跑
tools/local/verify.sh --full --llm         # 再加: 大模型依赖项 (37 样本解析 + 15 条自然语言建表)
```

- `up.sh` 会起两组容器: `tools/local/compose.yml` (元数据库 + Demo ERP/MES/QMS + Demo 图) 与
  `tools/local/zz-test.yml` (PostgreSQL / MySQL / 金仓 / 达梦 / Neo4j 五个待对接靶实例), 然后自动执行
  `demo/generate_sources.py` 灌靶实例数据 (每库 10+ 张表, 达梦/金仓走真实方言 DDL, 并建达梦只读账号),
  Core 就绪后由 `tools/local/seed_sources.py` 幂等登记 eam / wms / lims / lims_ddl / srm / trace 六个数据源,
  逐个测试连接并首次扫描。重复运行安全, 已有数据不覆盖。
- 不要大模型也能跑: 不设 `DEEPSEEK_API_KEY` 时规则规划可用, `verify.sh --full` 仍然全通过; `--llm` 会明确报出
  “AI Plane 未加载大模型”, 不会伪造结果。
- `verify.sh` 的结果写入 `tools/local/.run/verify.json` (逐项 PASS / FAIL / SKIP、时间、端口), 有失败项时退出码非 0;
  每步完整日志在 `tools/local/.run/verify-<n>.log`。
- `--full` 会在靶实例里建随机命名的临时表并回读元数据 (结束即清理); 达梦的临时表不自动删除 —— 达梦走 Core 的
  受限 JDBC 通道, 该通道按安全白名单只允许 CREATE / INDEX / COMMENT, 不放开 DROP。用 `--no-ddl-live` 可跳过这一步。
- 端口冲突时, `up.sh` 与 `verify.sh` 用同一组覆盖参数, 例如
  `CORE_PORT=3001 AI_PORT=8101 tools/local/up.sh` 之后 `CORE_PORT=3001 AI_PORT=8101 tools/local/verify.sh --full`。

**部署到服务器**: `tools/deploy/` (全部跑在 Docker 里, 服务器不需要 Java / Python / Node)。先构建 Core
(`cd apps/core && clojure -T:build all`), 再 `tools/deploy/push.sh <ssh 主机> /mnt/smart-data`: 上传后在服务器上生成随机密钥、
导入 Demo 数据、把 Demo 账号改成随机密码 (`config/accounts.txt`), 通过 nginx 对外开放 3300 端口; 部署后用
`python3 tools/deploy/smoke.py http://<服务器>:3300 <账号文件> --kb demo/kb` 做接口冒烟测试。详见 `tools/deploy/README.md`
(含老版本 Docker 的镜像拉取与 seccomp 兼容处理)。

下面 1–4 节是手工搭建与 REPL 开发的方式。

## 1. 数据库

```bash
# 元数据库 (Core 启动时 migratus 自动建表)
createuser -P askdata                       # 密码 askdata
createdb -O askdata askdata_dev && createdb -O askdata askdata_test
psql -d askdata_dev -c 'create extension pg_trgm; create extension pgcrypto'   # 需超级用户
psql -d askdata_test -c 'create extension pg_trgm; create extension pgcrypto'
# 可选: 向量召回用 pgvector 持久化与检索 (没有也能运行, AI Plane 会退回内存索引)
#   macOS: brew install pgvector    Ubuntu: apt install postgresql-16-pgvector
psql -d askdata_dev -c 'create extension vector'; psql -d askdata_test -c 'create extension vector'

# Demo 业务库 (见 docs/design/07)
python3 demo/generate.py
createdb demo_erp && psql -d demo_erp -f demo/erp_schema.sql -f demo/out/erp_data.sql
mysql -e "create database demo_mes character set utf8mb4"
mysql --default-character-set=utf8mb4 demo_mes < demo/mes_schema.sql
mysql --default-character-set=utf8mb4 demo_mes < demo/out/mes_data.sql
```

## 2. AI Plane

```bash
cd services/ai
pip install -e '.[dev]'           # 含知识库的资料解析 (pdfplumber / python-docx / openpyxl / python-pptx)
export AI_PLANE_TOKEN=dev-ai-plane-token PLAN_SIGNING_KEY=dev-plan-signing-key-change-me
export ASKDATA_META_DSN="host=localhost dbname=askdata_dev user=askdata password=askdata"
export ASKDATA_DATASOURCES='{"erp":{"type":"postgresql","host":"localhost","database":"demo_erp","user":"...","password":"..."},
                             "mes":{"type":"mysql","host":"localhost","database":"demo_mes","user":"...","password":"..."}}'
# 向量召回: 首次启动下载 BAAI/bge-small-zh-v1.5 (约 90 MB) 到缓存目录; 离线环境预先放入该目录。ASKDATA_EMBED=off 可关闭
export ASKDATA_EMBED_CACHE=~/.cache/askdata/fastembed      # ASKDATA_VECTOR_STORE=auto|pgvector|memory
# 数据源密码的主密钥 (base64 的 32 字节, 与 Core 相同; 开发环境不设则用内置的开发密钥, 生产必须设置)
# export ASKDATA_MASTER_KEY=$(openssl rand -base64 32)
# 可选: 大模型 (不配置则使用规则规划; 配置后默认混合模式: 规则可信时不调模型)
# key 只放进进程环境变量 (或密钥管理服务), 不要写进仓库里的任何文件
# export ASKDATA_LLM_PROVIDER=openai ASKDATA_LLM_BASE_URL=https://api.deepseek.com/v1 ASKDATA_LLM_MODEL=deepseek-chat ASKDATA_LLM_API_KEY=...
# export ASKDATA_PLANNER_MODE=hybrid          # rule | hybrid | llm
uvicorn askdata.app:app --port 8100 --reload
pytest -q                                     # 需要 Demo 库; 连接配置见 tests/conftest.py 或 ASKDATA_DATASOURCES
python -m askdata.eval.run_planner --set paraphrases   # 规划器泛化评测 (--set acceptance / recall; --vectors off 对比)
python -m askdata.eval.run_planner --set acceptance --mode llm --repeat 3   # 大模型: MVP 标准为连续 3 轮全部通过
```

## 3. Core: REPL 驱动开发 (推荐)

**只启动一次 JVM**, 之后所有改动通过 nREPL 热加载。

```bash
cd apps/core
clj -M:dev:repl          # 无头 nREPL, 端口 7888 (带 cider-nrepl 中间件)
```

用编辑器连接 `localhost:7888` (Calva: *Connect to a running REPL*; CIDER: `cider-connect-clj`; Cursive: Remote REPL), 然后在 `user` 命名空间:

```clojure
(go)                                   ; 启动 integrant 系统 (HTTP 3000, 应用内 nREPL 7001)
(require '[hongchuang.askdata.seed :as seed])
(seed/seed-demo! (:db.sql/query-fn state/system))   ; 发布 Demo 语义模型 + 用户 (密码 demo123)
(reset)                                ; 改完代码后: 重新加载变更的命名空间并重启系统, 秒级
(require 'kaocha.repl) (kaocha.repl/run :unit)      ; 在 REPL 里跑测试
(update-deps)                          ; 改了 deps.edn 后热加载新依赖, 无需重启
(kit/list-modules) (kit/install-module :kit/metrics) ; kit 模块
```

可选环境变量: `ASKDATA_RESCAN_HOURS=24` — 每隔 N 小时对所有可用、扫描过的数据源各发起一次后台扫描, 发现表结构变化时在数据源详情页提示 (默认 0 = 关闭, 只在界面上手动 “重新扫描”)。

没有编辑器时, 也可以在终端里对同一个 REPL 求值:

```bash
python3 tools/nrepl_eval.py '(reset)'
python3 tools/nrepl_eval.py "(kaocha.repl/run 'hongchuang.askdata.policy-test)"
```

命令行一次性跑测试 (CI 用, 使用 test 配置: HTTP 3100 / nREPL 7101 / askdata_test 库): `clojure -M:test` (`clj` 需要 rlwrap, CI 里用 `clojure`)。

> 在 REPL 里跑测试时复用的是 dev 系统和 askdata_dev 库。会发布/回滚版本的 `semantic.service-test` 检测到不是 askdata_test 库时自动跳过, 以免污染开发数据; 完整覆盖请用 `clojure -M:test`。

## 4. 前端

```bash
cd apps/core
npm install
npx shadow-cljs watch app        # 热重载; shadow 的 nREPL 在 7002, 连接后 (shadow/repl :app) 进入浏览器 REPL
npm test                         # 前端单测 (node)
```

打开 http://localhost:3000 , 用 `admin` / `zhangwei` (华东销售代表, 有行级权限) 等 Demo 账号登录, 密码 `demo123`。
界面基于 Ant Design 6。`lisi` (数据建模师) 登录后左侧菜单出现 **数据接入 → 数据源** 与 **语义模型 → 数据集与关系 / 指标 / 同义词 / 知识图谱 / 版本与发布**: 编辑、试算、同义词都只改工作区, 发布后才对问数生效, 可随时切回任一历史版本; 知识图谱可切换 “生效版本 / 工作区” 查看, 双击节点以它为中心展开。
`admin` 另可登记数据源: 新建向导 (连接信息 → 测试连接与只读验证 → 保存并扫描) → 详情页浏览字段与样例 → 勾选表 “生成语义草稿” → 在 “数据集与关系” 调整 → 从度量候选定义指标 → 发布。扫描在后台进行; 与上次扫描相比表结构有变化时弹出 “表结构变化” 并列出受影响的语义对象 (不会自动修改它们)。Core 与 AI Plane 需要相同的 `ASKDATA_MASTER_KEY` (Core 加密、AI Plane 解密)。
**质量与管理** 菜单: `lisi` 可用 **评测** (导入 Demo 验收集, 按版本/标签运行, 逐题看检查项与差异) 与 **问数运营** (失败/拒答/澄清/差评的问题, 补同义词或加为验收用例); `admin` 另有 **用户与角色** (角色、属性如 regions)、**数据权限** (行级策略、数据源与指标授权, 右侧 “模拟” 以某用户身份看审批结果) 与 **审计日志** (表格 / 时间线)。问数运营、审计与评测结果都能打开 **问答追溯** 抽屉 (回答、口径、SQL、理解过程与耗时、审计)。版本与发布页的 “对比” 看两个版本 (或版本与工作区) 的字段级差异。
**数据接入 → 知识库** (`lisi` / `admin`): 上传 `demo/kb/` 下的四份 Demo 资料 (口径手册、差旅制度、客户分级规则、销售政策培训), 解析完成后
用 `zhangwei` 问 “回款率怎么算?”“一线城市出差住宿标准是多少” 会按资料回答并标注出处, 问 “今年的回款率是多少” 会拒答并附上相关资料;
在知识库页对口径手册 “提取口径建议” 可以把 “营业收入” 等说法加为同义词 (需要大模型)。

前端路由用 `#` 片段 (`/#/model/metrics/metric.sales_revenue`), 服务端只需提供首页。

端到端验收 (Playwright, 需 Core + AI Plane + Demo 库已启动、前端已编译):

```bash
pip install playwright && playwright install chromium
python3 tools/e2e_metric_flow.py --shots /tmp/e2e     # 新建指标 → 试算 → 保存 → 同义词 → 发布 → 问数生效 → 知识图谱 → 向量召回澄清 → 回滚 → 恢复
python3 tools/e2e_datasource_flow.py --shots /tmp/e2e-ds   # 新建数据源 → 扫描 → 样例 → 生成草稿 → 定义指标 → 调整数据集 → 发布 → 问数 → 清理 (连接信息取 ASKDATA_DATASOURCES 的 erp)
python3 tools/e2e_terms_flow.py --shots /tmp/e2e-terms     # 测试链接 → 从近邻加同义词 → CSV 导入 → 发布 → 问数命中 → 澄清选择生成建议 → 审核 (需要向量召回)
python3 tools/e2e_eval_flow.py --shots /tmp/e2e-eval       # 导入 Demo 验收集 → 按标签运行 → 写错期望的用例失败并展开差异 → 重跑失败的用例 → 发布前评测 (候选版本)
python3 tools/e2e_admin_flow.py --shots /tmp/e2e-admin     # 用户属性 → 模拟 (注入/停用策略/指标 deny/列级脱敏) → 审计过滤 → 问数运营 (合并、加为用例、补同义词)
python3 tools/e2e_relgraph_flow.py --shots /tmp/e2e-relgraph  # 关系图: 检查与发布校验 → 拖拽连线建关系 (预填外键) → 跨数据源标红 → 删除
python3 tools/e2e_labels_flow.py --shots /tmp/e2e-labels   # 中文名称建议 (需要大模型; 没有时只验证提示)
python3 tools/e2e_scan_flow.py --shots /tmp/e2e-scan       # 后台扫描: 改临时库的表结构 → 重新扫描 → 表结构变化与受影响对象 → 扫描记录 (需要建库权限)
python3 tools/e2e_kb_flow.py --shots /tmp/e2e-kb           # 知识库: 上传四种格式 → 检索测试 → 按资料回答 (出处) / 可见范围 / 拒答附资料 → 提取口径建议
services/ai/.venv/bin/python tools/e2e_source_roster.py --base http://localhost:3100   # 数据源清单只读走查: 10 个条目的类型/地址/表数逐格比对 → 金仓靶库详情
services/ai/.venv/bin/python tools/check_datasources.py --base http://localhost:3100   # 逐个数据源: 测试连接 (版本号/时延/只读) → 同步扫描表结构
```

## 5. 常见问题

- `(reset)` 报 `Alias ... already exists`: 测试命名空间残留, 执行 `(doseq [n (filter #(re-find #"-test$" (str %)) (map ns-name (all-ns)))] (remove-ns n))` 后再 `(reset)`。
- AI Plane 报 `signature_invalid`: 检查两边的 `PLAN_SIGNING_KEY` 是否一致。
- 行级权限不生效: 确认用户 `attributes` 中有对应属性 (如 `{"regions": ["华东大区"]}`), 值 `*` 表示不限制。
- `up.sh` 卡在 “启动数据库 … neo4j Waiting”, `docker ps` 里 neo4j 长时间 `(health: starting)`: 不要把健康检查探针换回 `cypher-shell` —— 它每次要起一个 JVM, 内存紧张的机器 (Docker VM 8 GB、十个容器) 上十几秒都起不来, 超时残留的 JVM 堆在容器里反而把 Neo4j 自己挤死 (exit 137)。compose 里已改用 `bash` 的 `/dev/tcp` 探针, 并显式压住堆 (512m) 与 pagecache (256m); 若仍卡住, `docker compose -f tools/local/compose.yml up -d --force-recreate neo4j` 让新配置生效 (单纯 restart 不会换掉探针)。

## 当前进度

| 路线图项 | 状态 |
|----------|------|
| ClojureScript React 基础工程 | ✔ kit `:kit/cljs` + `:kit/reagent`, re-frame 问数工作台 (登录/对话/答案卡片/口径标签/图表/澄清/追溯抽屉) |
| 数据库连接验证 | ✔ PostgreSQL + MySQL/MariaDB, 只读事务 + 超时 |
| QueryPlan 原型 | ✔ 协议 1.0, Pydantic + Malli 双端, 契约测试 |
| 模型调用链 | ✔ LangGraph 规划图 (规则草稿 → 大模型 → 校验重试 → ground (不静默替换口径) → 兜底澄清), OpenAI 兼容 (DeepSeek) / Anthropic 客户端; DeepSeek 实测见下一行 |
| 20 个标准问题端到端闭环 | ✔ 规则规划器 25/25 (含 5 个守护用例); 编译结果与黄金 SQL 20/20 一致; 泛化集 17/20。**DeepSeek**: 25/25 (llm 模式连续 3 轮 75/75)、泛化集 20/20、召回集 12/12 |
| 界面 | ✔ 全部页面改用 Ant Design 6 (侧边菜单 + 顶栏 + 面包屑, 生效版本标签) |
| 指标管理界面 | ✔ 指标列表 (表格: 搜索/类型与标签筛选/状态/显示已废弃) · 编辑器 (原子/比率/派生, 口径过滤, 时间维度, 格式, 可用维度, 同义词, 修改历史, 乐观锁, 废弃/恢复, 离开确认) · 试算 (未保存定义即可试算, 图表 + 表格 + SQL) · 发布对话框 (变更清单 + 校验 + EXPLAIN) · 版本列表 (切换/回滚, 与上一版本/工作区/任一版本的字段级对比); Playwright 端到端通过 |
| 知识图谱 | ✔ 由语义对象自动生成 (指标/维度/数据集/同义词, 计算自/分子分母/可按…分析/同义/值别名/歧义), 全景与聚焦展开, 体检 (悬空同义词、孤立对象、没有同义词的指标); AntV G6 |
| 向量召回 | ✔ 本地 bge-small-zh + pgvector (无扩展时内存): 未命中指标给候选澄清/拒答建议, 维度值模糊匹配, 大模型上下文补漏; 召回集 12/12, 标准问题不退步 |
| 数据源管理 | ✔ 登记 (AES-256-GCM 加密密码) / 测试 (连通 + 只读验证) / 扫描 (表、字段、主外键、注释、画像, 按命名推断外键) / 样例数据 / 删除; 新建向导 + 详情页; **后台扫描** (扫描记录、同一数据源同时只能一个) 与 **表结构变化提示** (新增/删除的表与字段、类型变化, 受影响的语义对象与原因, 一键去处理), 可选定时重新扫描; Playwright 端到端通过 |
| 从 Schema 生成语义草稿 | ✔ 选表 → 数据集/维度/关系草稿 (确定性规则; 已建模跳过; 废弃后重新生成沿用原 ref) + 度量候选 → 一键进入新建指标; 大模型补全中文名称 (建议 → 确认后采纳); Playwright 端到端通过 |
| 知识库 (业务资料) | ✔ 上传 PDF / Word / Excel / PPT / TXT / Markdown (后台解析, 按页/章节/工作表/幻灯片切分并标位置) · 按角色的可见范围 · 混合检索 (本地向量 + 关键词) 与检索测试 · 问数时知识类问题按资料回答并标注出处 (只依据片段, 引用与数字校验; 没有大模型时摘录原文), 没有对应指标而拒答时附相关资料 · 从资料提取同义词/口径说明/指标候选, 建模师确认后写入工作区; Playwright 端到端通过 |
| 数据集与关系 | ✔ 列表 + 抽屉: 名称/主键/默认时间/明细字段, 维度增改废弃 (从字段添加)、敏感级别, 关系增删; 关系图 (G6 分层布局, 按数据源着色, 结构检查与发布校验标红, 拖拽连线建关系并预填外键); Playwright 端到端通过 |
| 同义词管理 | ✔ 表格 (状态筛选、批量采纳/拒绝/删除、悬空提示) · 新建/编辑 (同义词/值别名/歧义词) · CSV 导入 (预检) 导出 · 测试链接 (句子着色、未识别说法的向量近邻一键加词) · 问数澄清选择 → 同义词建议待审核; Playwright 端到端通过 |
| 评测 | ✔ 用例管理 (导入 Demo 验收集 / YAML, 启停) · 运行 (版本、全部/标签/上次未通过/指定用例) · 后台以提问人身份走真实问数链路 · 逐题检查 (意图/计划/图表/结果 vs 黄金 SQL/安全/追溯) 与失败差异 · 重跑失败 · **发布前评测** (发布向导: 校验 → 候选版本评测 → 激活, 版本列表显示评测结果); DeepSeek 混合模式 25/25; Playwright 端到端通过 |
| Demo 数据与数据源清单 | ✔ `demo/semantic_model.json` 声明 10 个数据源 (4 个 Demo 业务库 + 6 个异构靶库: PostgreSQL / MySQL / 金仓 / 达梦 / Neo4j / SQLite), 连接地址写成 `{{环境变量}}`、密码只写 `password_env` 变量名; `demo/render_model.py` 按本机环境渲染, `seed` 按编码幂等登记并用与界面同一条代码路径加密密码; 靶库模拟数据由 `demo/generate_sources.py` 生成 (建表语句复用 `askdata/ddl/compile.py` 的方言编译器); `tools/local/up.sh` 一次拉起平台库 + 六个靶库; 实测见 `docs/design/07-demo-and-acceptance.md` |
| 管理 | ✔ 用户与角色 (属性编辑器、功能权限) · 数据权限 (行级策略开关即时生效、数据源授权矩阵、指标 allow/deny、列级策略 脱敏/禁止、模拟审批) · 审计日志 (动作前缀/操作人/时间/对象过滤, 分页; 表格与按天分组的时间线, 中文动作名) · 问数运营 (合并相同问题、补同义词、加为验收用例、差评处理) · 问答追溯抽屉 (运营、审计、评测结果均可打开); Playwright 端到端通过 |
