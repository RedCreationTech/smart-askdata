# 智治引擎 Windows 能力复测包

将 ZIP 解压到短路径（例如 C:\FieldQA）。目标环境为 Windows x64，已启用虚拟化和 WSL 2，Docker Desktop 的 Linux 容器引擎已启动，已安装 Microsoft Edge。预留约 10 GB 可用空间用于解压、镜像、基准数据卷和测试记录。Core、AI、浏览器驱动和两个数据库都使用包内文件。请使用现场赛专用测试电脑或专用 Docker 环境。

## 运行

1. 双击 **Verify.cmd** 校验解压目录。程序按 manifest.json 检查每个交付文件的 SHA-256。
2. 双击 **Test.cmd**。首次会加载两个 x64 Linux 镜像，在本地 PostgreSQL 装入容量数据、回读七个核对值并恢复元数据库。独立 Neo4j 装入 30 个质检批次和 3 个站点。程序启动本机 Java 与 Python，按 P1、P2、质检治理、拖拽画布、P3 和 P4 顺序评测，结束后关闭本轮 Java 和 Python 子进程。数据库卷保留，重复测试复用容量表，导入任务使用新建表。
3. 打开 **run** 下本次时间命名的目录。P1.json、P2-1 至 P2-3.json、flow.json、P3.json、P4-browser.json 记录各项的通过状态。canvas/result.json 及截图记录从空画布拖入节点、连接、试算和保存的结果。浏览器记录包含逐轮耗时、资源时间线和截图，core.log 与 ai.log 用于定位启动或业务错误。
4. 要手工演示可运行 **Start.cmd**，打开 http://127.0.0.1:13111，使用实验账号 admin 和口令 demo123。关闭前在命令行按 Ctrl+C。首次在空库演示发布流程可先执行 Test.cmd。

## 测量范围

- P1 对 2,000 万行数据做一次全表画像。P2 将 3 万行 CSV 由产品解析、建表、写入、回读并完成治理画像，报告三次单批耗时及折算吞吐量。
- P3 使用包中准备好的 400 个独立合成用户。每人持有各自的登录会话，20 名建模用户同步对三万行表执行全表画像。比较服务端统计查询区间、任务结果和两个数据库的死锁计数。
- P4 默认用 Edge 逐页测登录、解析、数据源、治理编排、图关系挖掘和资产目录。每页 10 次空 HTTP 缓存和 10 次复用缓存。图关系页面需显示“33 节点”，其余页面的业务就绪条件见 tools/browser.cjs。
- 这套配置用于 Mac 能力版本的 Windows 复测。Core 直接服务本机浏览器。正式网关拓扑、LLM 离线推理、IDE 插件与五库整体验收另行记录。当前包带 PostgreSQL 和 Neo4j 两种基准库。

包内含 Temurin 21 x64 JRE、CPython 3.12 x64 及预装依赖、Node x64、Playwright、生产 JAR、DuckDB 的两个 Windows 扩展、四档 CSV、基准镜像和纯合成元数据库。400 个预置测试账号仅用于此隔离环境。首次运行生成的数据库口令和服务密钥保存在 run/local.json，与该测试数据卷配套保留。主机端口为 13111、18111、17411、56432 和 57689。Docker 项目名为 zhizhi-field、zhizhi-field-graph。测试结束可使用以下命令暂停独立数据库并保留数据卷。

```powershell
docker stop zhizhi-field-pg-1 zhizhi-field-graph-neo-1
```
