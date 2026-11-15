# 指标 5 验收记录：图关系挖掘

> 验收日期：2026-10-28（Asia/Shanghai）
> 验收分支：`feat/zhizhi-dm-jvm`（worktree `wt-dm`）
> 环境：Core `127.0.0.1:3110`、AI Plane `127.0.0.1:8110`、Neo4j `bolt://127.0.0.1:57687`
> 原则：所有"与 Neo4j 一致""≥500 节点"的结论都由驱动层独立基准或真实浏览器像素核对得出，不靠页面存在推定。

## 0. 结论

| 需求 | 本期实测 | 证据 |
|---|---|---|
| 5-A1 关系查询（≥2 跳） | depth=2 返回 136 节点（135 个两跳邻居 + 起点），与驱动算出的两跳可达集合完全相同，最大跳数 2 | `neighbors.two_hop_set_matches_neo4j` |
| 5-A2 最短路径与官方一致 + 最大深度 | 4 跳路径与 Neo4j `shortestPath` 跳数相同，**elementId 序列逐节点相同**；`max_depth=3` 明确返回"未找到"，`max_depth=4` 命中 | `shortest_path.matches_neo4j_official`、`shortest_path.max_depth_is_enforced` |
| 5-A3 社区发现（≥500 节点） | 全图 629 节点 / 1683 边参与，Louvain 得到 15 个社区，模块度 0.4076，129 ms（接口轮）/ 230 ms（14:38 浏览器重跑）；3 个社区的内部边与成员由驱动独立复核 | `community.louvain_on_full_real_graph` 等 |
| 5-B1 交互式图视图 | 真浏览器：单击节点弹出 8 条属性、拖拽节点移动 139 px、滚轮缩放视图变化 1.334 倍 | `canvas.click_node_shows_props` 等 |
| 5-B2 社区着色 + 成员数 | 15 个社区 15 种颜色；画布上每种颜色都真的渲染出来；列表逐社区给出规模、标签构成与成员（每社区展示 8 个） | `community.color_per_community` 等 |
| 5-C1 挖掘结果回写本体 | 17 个对象进入业务本体并带 `graph_mining` 来源（7 实体 + 10 关系，含样例边）；重复回写全部 `object.exists`，不产生重复对象 | `writeback.visible_in_ontology_with_provenance` |

## 1. 被测图与入口

- 数据源 `kg`（Neo4j，质量追溯知识图谱）：**629 节点 / 1683 关系**，8 类标签：Process 480、Batch 60、Defect 25、Component 24、Worker 15、Device 12、Supplier 8、Equipment 5。
- 入口：侧边栏「图关系挖掘」（`#/graph-mine`），五个页签：实体检索 / 最短路径 / 社区发现 / 模式回写 / 只读 Cypher。
- 基准来源：验收脚本用 `neo4j` 驱动直连同一实例，把 Cypher 结果作为"官方答案"，不经过平台。

## 2. 逐条对照

### 2.1 5-A1 关系查询（≥2 跳）

| 项 | 平台 `/graphmine/neighbors` | 驱动独立计算 |
|---|---|---|
| depth | 2 | `shortestPath((a)-[*1..2]-(b))` 去重计数 |
| 节点数 | 136（含起点） | 135（不含起点） |
| 集合差异 | 缺失 0、多出 0 | — |
| 返回节点中距起点的最大跳数 | 2 | — |
| 截断 | `truncated=false` | — |

结论：两跳展开不是"有结果就算"，而是与图数据库逐节点对得上；返回集合里确实存在 2 跳节点。

### 2.2 5-A2 最短路径（与 Neo4j `shortestPath` 官方结果一致 + 最大深度）

基准选点：由驱动在起点 4 跳内取最远节点（`shortestPath((a)-[*1..4]-(b))`），得到一对 4 跳实体。

| 项 | 平台 | Neo4j 官方 |
|---|---|---|
| 跳数 `length` | 4 | 4 |
| 节点序列（elementId） | 5 个节点 | 5 个节点，**逐节点相同** |
| 逐跳连通性 | 4 段全部在 Neo4j 中真实相连（`OPTIONAL MATCH (a)-[r]-(b)` 每段 ≥1 条边） | — |
| 边数 | 4 | 4 |
| 简单路径 | 5 个节点互不重复 | — |

最大深度：同一对端点，`max_depth=3` → `found=false`，提示"在最大深度 3 跳内没有连通路径"；`max_depth=4` → `found=true`，`length=4`，响应回显 `max_depth=4`。

页面侧：最短路径页签与「全部简单路径」共用这对端点，全部简单路径回显"20 条简单路径 · 跳数分布 6 / 7 / 8""深度上限 8 · 条数上限 20""可达 521 / 全图 629 节点"（见 `graphmine-mining.json` 中的 `browser_walkthrough`，为人工逐步点击记录）。

### 2.3 5-A3 社区发现（≥500 节点真实图）

默认规模 600 节点时接口如实返回 `sampled=true`（`community.sampled_scope_disclosed`）；验收要求"≥500 节点的真实图数据"，因此正式用例把上限提到 2000，让**全图 629 节点全部参与**：

| 项 | 值 |
|---|---|
| 算法 | `networkx-louvain`（`seed=42`，同图可复现） |
| 参与计算 | 629 节点 / 1683 边（= 全图，`sampled=false`） |
| 社区数 | 15 |
| 社区规模（降序） | 92、62、60、58、48、48、45、38、37、36、36、28、21、10、10（合计 629） |
| 模块度 | 0.4076 |
| 耗时 | 129 ms（接口轮）；14:38 浏览器重跑 230 ms |

划分不是"随机分组"：取最大的 3 个社区，用驱动直接回图核对——

| 社区 | 规模 | 成员在 Neo4j 中存在数 | 社区内部有向边数（驱动统计） |
|---|---:|---:|---:|
| 社区 0 | 92 | 92 / 92 | 141 |
| 社区 1 | 62 | 62 / 62 | 84 |
| 社区 2 | 60 | 60 / 60 | 88 |

### 2.4 5-B1 交互式图视图

用 Playwright 无头 Chromium（1680×1200 真实视口）走查，全部为真实鼠标事件：

| 交互 | 结果 | 读数 |
|---|---|---|
| 单击节点 | 弹出「已选节点」面板 | `B049`（Batch），8 条属性：`batch_no LOT-2026-049 / code B049 / component_code CP01 / demo true / equipment_code EQ04 / produced_at 2026-07-25 / qty 20 / status 合格` |
| 拖拽节点 | 节点跟手移动 | 从 (250,430) 拖到 (370,500)，落点偏差 0 px，位移 139 px |
| 滚轮缩放 | 视图放大 | 彩色内容横向范围 623 px → 831 px（1.334 倍） |

单击位置由画布像素直方图算出（取某社区颜色连通块的质心），不是按坐标猜点；拖拽与缩放后的新位置同样用像素块复核。

### 2.5 5-B2 社区按颜色区分 + 成员数统计

- 每个社区一种颜色：15 个社区 → **15 种不同颜色**（社区列表圆点与画布填充取自同一函数）。
- 画布真的画了：像素直方图里 15 种社区颜色各自出现 725～6848 px，说明不是只改了图例。
- 图例：前 8 个社区显示"社区 N · 规模"，其余折叠为"+7 个社区"；图例单独占一行，不再挤压"关系画布"标题。
- 每个社区卡片给出：规模（"92 节点"）、标签构成（`Process · 69 / Batch · 10 / Component · 4 / Worker · 4 / Defect · 2 / Device · 1 / Equipment · 1 / Supplier · 1`）、成员名（每社区展示 8 个，全量划分保留在 `assignment` 中）。
- 规模合计 629 = 参与计算节点数，与 app-db `scanned_nodes`、画布节点数三者一致。

### 2.6 5-C1 挖掘结果回写本体

- 关系模式页签在全图上发现 **10 种** `(源标签)-[关系类型]->(目标标签)`，每条都附真实度数依据，例如 `Batch -[UNDERGOES]-> Process`：480 条边、源最大出度 8、目标最大入度 1 → 推断 `one_to_many`。
- 回写预览（`confirm=false`）与实际写入的清单一致；写入只落**语义工作区草稿**，不写图数据。
- 当前业务本体中含 **17 个** `provenance.mode = graph_mining` 的对象（7 实体 + 10 实体关系），全部带 `datasource=kg`，关系还带 `distinct_src/distinct_dst` 与一条样例边（如 `B001 → 相控阵雷达`），页面上可回答"这条关系凭什么在这儿"。
- 重复回写：`would_create=0`、8 个复用、10 个 `object.exists` 跳过，工作区对象数不变（幂等）。

## 3. 权限与失败边界

| 场景 | 行为 |
|---|---|
| 未授权数据源 | 403（`check-source!`） |
| 业务用户回写本体 | 403 `auth.forbidden`（需要模型编辑权限） |
| 写型 Cypher（`DETACH DELETE`） | 422 `graph.cypher_readonly`，只允许 MATCH/WITH/RETURN 与 `db.*`/`gds.*` 只读过程 |
| 起点=终点 | 422 `graph.path_same_node` |
| 深度超限 | 后端夹取 1..10（最短路径）/1..8（全部简单路径），并在响应里回显实际生效值 |
| 返回行数 | 只读 Cypher 最多 200 行、邻居最多 2000 条路径、社区最多 2000 节点，均带 `truncated`/`sampled` 披露 |

## 4. 证据与复跑

- [graphmine-mining.json](evidence/closure/graphmine-mining.json)：26/26，覆盖 5-A1/5-A2/5-A3/5-C1 的接口与驱动对基准。
- [graphmine-browser.json](evidence/closure/graphmine-browser.json)：17/17，覆盖 5-B1/5-B2 的真浏览器交互与像素核对。
- 截图：[社区发现](evidence/closure/screenshots/01-graphmine-communities.png)、[单击节点属性](evidence/closure/screenshots/02-graphmine-node-selected.png)、[拖拽](evidence/closure/screenshots/03-graphmine-node-dragged.png)、[缩放后](evidence/closure/screenshots/04-graphmine-zoomed.png)。

```bash
# 接口 + 驱动基准 (需要 neo4j 驱动, 用 AI Plane 的虚拟环境)
services/ai/.venv/bin/python tools/e2e_graphmine_flow.py --base http://127.0.0.1:3110
# 真浏览器交互 (需要 playwright)
PLAYWRIGHT_DIR=/path/to/node_modules node tools/e2e_graphmine_browser.cjs --base http://localhost:3110
```

前置：Core、AI Plane 已启动，`admin` 对 `kg` 有授权，Neo4j 口令通过 `NEO4J_LOCAL_PASSWORD` 传入（脚本默认值仅用于本机演示实例）。

## 5. 已知限制（如实）

- **等长最短路径不唯一**：本次平台返回的节点序列与官方结果完全相同，但两点间若有等长路径，Neo4j 不保证每次返回同一条；脚本因此同时断言跳数相等、端点正确、逐跳在图中真实相连。
- **社区成员列表只回前 8 个**：页面卡片展示 8 名成员便于阅读，完整划分在响应的 `assignment`（元素 → 社区）里，规模统计按全量计算。
- **社区发现是启发式**：Louvain 固定 `seed=42` 保证同图可复现，但换数据或换种子会得到不同划分；页面同时展示模块度，不做"唯一正确答案"的表述。
- **画布依赖真实视口**：隐藏/零尺寸视口下 G6 不绘制像素，因此交互验收必须用 Playwright 之类的真实视口，不能只看 DOM。

## 6. 本次验收发现并修复

1. **社区颜色会重复**：配色按 `mod 10` 取色板，15 个社区时社区 0 与社区 10 同色，"按颜色区分"不成立。改为色板用完后按黄金角色相 + 三档明度生成，实测 15 个社区 15 种颜色（21 个社区时同样 21 种）。
2. **图例挤掉标题**：图例放在卡片 `extra` 里，宽屏下把"关系画布"标题压成"关…"。图例改为独立一行。
3. **重跑脚本会丢人工证据**：`graphmine-mining.json` 里的人工浏览器走查记录会被脚本重写覆盖，已改为读取旧文件并保留 `browser_walkthrough`。
4. **社区默认规模是抽样**：默认 600 节点对 629 节点的图是 `sampled=true`。验收改为全图（上限 2000），同时保留一条"抽样必须如实披露"的断言。
5. **5-A1/5-A2 原先只验证"有结果"**：补充驱动基准，把"至少两跳""与官方 shortestPath 一致""最大深度真的生效"变成可断言事实。
