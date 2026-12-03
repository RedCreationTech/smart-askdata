# Mac 五库接入、元数据采集与数据预览验收

2026 年 12 月 3 日，使用 Apple M1、macOS 26.5 和生产版 Chrome 页面，完成内部验收项 F01–F03。本轮编号 `e645f405`，数据为纸板质检合成样本。评测站点从新建向导登记五个实例，主站保留相同物理样本的可操作入口。[数据源页面](http://127.0.0.1:3111/#/sources) · [微软云扬实操录像](../../../artifacts/现场赛冲刺/Mac五库接入/五库接入与数据预览-云扬配音.mp4) · [页面结果及独立读数](../../../artifacts/现场赛冲刺/Mac五库接入/五库接入与数据预览实测.json)

| 验收项 | 页面操作 | 核验结果 |
|---|---|---|
| F01 五库接入 | 在「新建数据源」填入连接信息并测试，保存、扫描，打开详情页，刷新页面后再次测试。 | PostgreSQL 16.15、MySQL 8.4.13、达梦 DM8、金仓 V008R003C002B0290、Neo4j 5.26.32 Community 五库通过。每库各试一次错误口令和错误端口，10 次均提示失败并禁用下一步。Neo4j 另试不存在的库名，也被阻止保存。五个实例的版本分别对照独立 JDBC 或 Bolt 连接核验。 |
| F02 元数据采集 | 选中纸板质检表，查看字段类型、可空性、主键、外键和中文注释。图库查看批次与站点标签，以及检验关系的属性。 | 四个关系库各核对 5 个字段、1 个由两列组成的主键、1 条声明外键、表注释和字段注释，均与库内目录一致。PostgreSQL 额外验证了仅由字段名推断的关联。Neo4j 读回两个节点标签、一个检验关系类型，关系评分为整数，检验员为字符串，还逐条核对了起止节点。 |
| F03 数据预览 | 打开「样例数据」，观察排序键，依次点下一页和上一页。再试一张无主键的表。 | 四库均以复合键按批号、件号排序，第 1 页 20 行、第 2 页 3 行，共 92 行、460 个页面单元格与直连结果一致。返回首页得到相同的 20 行，末页禁用下一页。无主键表显示只开放首页的原因。图库按元素标识翻两页，30 个批次节点、30 条检验关系与直接执行的 Cypher 一致。 |

## 从主站复演

1. 在「数据源」打开名称带 `e645f405` 的纸板质检数据源，点击「测试连接」。详情页会显示数据库返回的版本和本次连接结果。金仓显示该实例的产品版本，Neo4j 按表单指定的数据库建会话。
2. 在任一关系库搜索 `qc_sheet_e645f405`。字段 `lot`、`piece` 共同组成主键。`station_id` 有声明外键，`note` 的注释为“质检备注”。PostgreSQL 的 `qc_notes_e645f405` 通过同名标识匹配一张查找表，但数据库目录中没有相应外键，页面将其标为“推断关联”。
3. 查看样例并翻页。记录按逆序写入，0001 保留前导零。同一批号的两件纸板按件号排序。数据包括 SQL NULL、文本 `∅`、文本 `NULL`、中文和空字符串。NULL 带灰底和提示，真正的空字符串在页面标为“空字符串”。本次金仓实例将写入的空字符串读回为 SQL NULL，页面也显示 NULL。名为 `__i` 的物理列完整显示业务编号。
4. 打开 Neo4j，搜索 `QcLot_e645f405` 或 `edge_QC_CHECKED_e645f405`，点对应表名后查看样例。用元素标识在节点页和关系页翻页，关系行能读到起止节点、评分和检验员。

## 复核与录制

从 `wt-dm` 运行，使用本机既有的 Docker 评测实例、JDBC 驱动、Chrome、Playwright、FFmpeg 和含 Neo4j 驱动的 AI 虚拟环境。环境变量 `FIELD_APP_PASSWORD` 为本机评测登录口令，`PLAYWRIGHT_DIR` 指向含有 `playwright-core` 的 Node 模块目录。微软语音服务仅在制作配音时使用。成片带有默认中文音轨与字幕。[样本与直连探针](../../../tools/field/access_sources.py) · [浏览器操作断言](../../../tools/field/record_access.cjs) · [录像和生产包校验](../../../artifacts/现场赛冲刺/Mac五库接入/版本与录像校验.json)

```bash
docker start zz-pg-test zz-mysql-test zz-dm-test zz-kes-test zz-neo4j-test
bash tools/field/start_mac.command
python3 tools/field/start_cross_lab.py
work="$(mktemp -d)"
site=http://127.0.0.1:3112
services/ai/.venv/bin/python tools/field/access_sources.py "$work/五库基准.json"
for db in eam wms lims_ddl srm kg; do
  node tools/field/record_access.cjs "$site" "$work/五库基准.json" "$work/pages" "$db" || exit 1
done
python3 tools/field/finish_cross_recording.py "$work/五库基准.json" "$work/pages" "$work/成片" --scenario access
```

新一轮会在隔离靶库创建不同名称的表和图标签。只复核本轮独立读数时，给 `access_sources.py` 加上 `--reuse e645f405`。录制脚本在已登记同一编码时会重新打开并复查该源，新编码才进入首次登记及错误输入验证。成片为五章，缩短了重复填表和等待扫描的部分，证据文件的 `source_intervals_ms` 保留每章使用的原片时间区间。Core 在临时元数据库执行 85 项测试、496 个断言，全部通过。AI 非数据库标记测试 326 项通过、40 项跳过、21 项由标记排除。表中各项另在五个实际数据库执行。图章节的登记及属性回读来自同一数据源的两次页面访问。节点和关系的 330 个页面单元格也与 Bolt 查询结果逐格核对。成片长 1 分 53 秒，含 15 段云扬旁白。
