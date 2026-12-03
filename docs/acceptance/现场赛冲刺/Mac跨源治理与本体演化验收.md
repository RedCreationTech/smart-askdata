# Mac 跨源治理与本体演化验收

2026 年 12 月 3 日，在 Apple M1、macOS 26.5 上使用生产版和 Chrome 完成 F14–F18。测试使用合成的纸板来料质检数据。三库联查从三个实际数据库独立读回，图的节点和有向边从 Neo4j 直接读取，本体发布结果从元数据库的生效指针和版本快照核对。运行编号为 `96da4504`。[实操录像](../../../artifacts/现场赛冲刺/Mac跨源治理/跨源治理与本体演化-云扬配音.mp4) · [独立读数与页面结果](../../../artifacts/现场赛冲刺/Mac跨源治理/跨源治理与本体演化实测.json) · [生产包和音视频校验](../../../artifacts/现场赛冲刺/Mac跨源治理/版本与录像校验.json)

| 验收项 | 评委可在页面上复做的操作 | 本轮结果 |
|---|---|---|
| F14 多源统一逻辑视图 | 打开「多源逻辑视图」的「纸板来料合格数量 · 96da4504」。查看三张源表、按批号关联的 SQL 和评分 ≥90 的过滤条件，执行查询。 | A 线合格入库数为 4，B 线为 2。只改 MySQL 中批号 0007 的入库数量，再次执行，A 变为 6，B 仍为 2。页面列出原来与新增的结果行，恢复源值后回到 4 和 2。三次结果均与独立 JDBC 读数一致。 |
| F15 图实体关系检索 | 在「图关系挖掘」选择 `INSPECTED_AT`，检索「质检批次 1」，点「展开两跳」。点击画布节点查看名称和库内编号。 | 两跳命中 10 个批次、1 个检查站和 10 条边。节点集合、边标识、起点与终点逐一吻合。实录点击了质检批次 10，页面属性为编号 10。 |
| F16 最短路径 | 选批次 1 为起点、批次 4 为终点，再把终点换为批次 2。 | 第一次得到「批次 1 → 检查站 1 ← 批次 4」，共 2 跳。路径按连通性查找，箭头显示数据库中的关系方向。第二次提示无连通路径，已清除旧路径。结果与直接执行的 Cypher 一致。 |
| F17 社区发现 | 在「社区发现」使用默认参数，查看全图和参与计算的规模、社区颜色与成员。 | Louvain 算法使用种子 42，全量计算 33 个节点、30 条边。得到 3 个社区，每组 10 个批次和 1 个检查站，模块度 0.6667。三组成员与图库读出的三个连通分量逐一吻合，画布同时显示三种颜色。 |
| F18 动态本体演化 | 在「模式回写」预览并写入候选。在「动态业务本体」编辑关系，在「本体版本与发布」发布并查看差异、回滚。每次切到「本体图谱」对同一实体重新查询。 | 30 条实际有向边推导出多对一，首次写入 11 个草稿对象。关系保留来源和推导依据。草稿阶段下游仍显示 v1。发布 v2 后关系改为「站点负责检验纸板批次」的一对多；回滚后，下游恢复 v1 的名称、方向和基数。 |

三个关系库各有四条源记录。样本包含低于门槛的检验分和无法匹配的批次，可检验过滤和关联是否真正生效。PostgreSQL、MySQL 使用挂接模式，达梦 DM8 在该次查询中物化了全部四行。页面显示每个来源的表名、执行方式和截断状态。

实录的四个章节从 00:00 三库联查、00:37 图查询、01:12 候选回写、01:28 发布与回滚开始，默认音轨为微软云扬普通话男声。发布专用站点使用独立元数据库。现场可在「本体版本与发布」复查版本 2（v1）和版本 3（v2）的差异。录像结束时版本 2 生效，工作区保留 v2 的编辑内容。主站仍使用原生效版 `demo-v1`。[打开评测站点的逻辑视图](http://127.0.0.1:3112/#/federation) · [本体版本与发布](http://127.0.0.1:3112/#/model/releases)

## 复跑

在已准备好评测库的 Mac 上，从 `wt-dm` 目录运行。数据库连接和本地 JDBC 驱动沿用建表评测环境。`FIELD_APP_PASSWORD` 使用当前评测账号口令，`PLAYWRIGHT_DIR` 指向含有 `playwright-core` 的 Node 模块目录。项目还需要本机 Chrome、FFmpeg、edge-tts 和已安装依赖的 AI 虚拟环境。微软语音服务用于生成旁白，成片的音轨已嵌入 MP4。[独立数据库探针](../../../tools/field/cross_sources.py) · [真实页面录制脚本](../../../tools/field/record_cross_governance.cjs)

```bash
docker start zz-pg-test zz-mysql-test zz-dm-test
bash tools/field/start_mac.command
python3 tools/field/start_cross_lab.py --new-workspace
export FIELD_META_DB="$(python3 tools/field/start_cross_lab.py --database-name)"
work="$(mktemp -d)"
site=http://127.0.0.1:3112
services/ai/.venv/bin/python tools/field/cross_sources.py prepare "$site" --out "$work/fixture.json"
for chapter in federation graph candidates evolution; do
  node tools/field/record_cross_governance.cjs "$site" "$work/fixture.json" "$work/pages" "$chapter" || exit 1
done
python3 tools/field/finish_cross_recording.py "$work/fixture.json" "$work/pages" "$work/成片"
```

`--new-workspace` 保留上一轮评测数据库，新建工作区用于演示首次写回。日常查看既有成果时直接运行 `python3 tools/field/start_cross_lab.py` 即可恢复上次工作区。复跑会另外创建带新运行编号的三张合成源表。各轮编号、视图、版本和成片校验值均可分别追溯。

生产构建的 ClojureScript 编译告警为 0。Core 在临时 PostgreSQL 库执行 85 项测试、496 个断言，全部通过。AI 侧以 `-m 'not db'` 运行，326 项通过、40 项跳过、21 项由标记排除。上表列出的页面流程另外连接真实数据库核验。本轮登记在 Mac 能力迭代栏。
