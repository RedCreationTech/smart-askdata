# 智治引擎 Windows x64 现场复测

双击同目录的 [现场操作清单](现场操作清单.html)，可在 Edge 离线查看或打印。洁净机先按清单运行 OfflineTest.cmd，保留首次移植证据。

用 Windows 11 x64、已开启硬件虚拟化的测试机，将主程序 ZIP 与五库数据源 ZIP 解压到同一父目录，得到一个 FieldQA 文件夹，例如 C:\FieldQA。建议 16 GB 以上内存、30 GB 可用磁盘，使用系统 Edge 进行页面响应测试。系统组件首次安装需要管理员权限。请在同一个目录操作，数据库卷和 run/local.json 中的本机生成密钥配套使用。

| 入口 | 用途 |
| --- | --- |
| Verify.cmd | 校验主包清单中的文件。两卷 ZIP 各有外部 SHA-256，补充卷的三个镜像由 Sources.cmd 再逐个校验。 |
| Prepare.cmd | 首次配置 WSL 2 和 Docker Desktop。使用随包的 WSL MSI 与 Docker 安装程序；按出现的安装或许可界面操作。如提示 3010，重启后再运行。已准备好的主机可直接启动。 |
| Start.cmd | 校验介质、启动本地容器引擎、加载 x64 基准库、初始化容量数据、安装本地助手、启动模型和业务系统，随后打开网页。账号 admin，演示口令 demo123。首次准备两千万行时间计入启动回执。 |
| Assistant.cmd | Start.cmd 显示就绪后打开隔离的 VSCodium 编辑器。打开一份文本，命令面板执行「智治：从当前样本生成解析代码」，填写列名与提取要求。查看或修改生成代码，执行「智治：对当前代码执行沙箱试跑」。 |
| Sources.cmd | Start.cmd 就绪后运行，一键加载随第二个 ZIP 提供的 MySQL、达梦和金仓 x64 镜像，登记数据源，准备四个关系库的质检样本、三库联查数据和图真值。打开 run/extra-truth.json 查看四库目录回读、三库 SQL 及实际结果。重启后再运行可复用数据。 |
| Stop.cmd | 在启动窗口按 Ctrl+C、关闭助手编辑器后运行。停止本包的基准库及已启动的扩展库，保留卷与实测数据。 |
| OfflineTest.cmd | 正式断网冷启动。先按上一行停止服务，关闭 Wi-Fi、拔掉有线网络、退出 VPN，或重启后断网。双击后在独立编辑器宿主中激活实际安装的插件，两次改变输入，运行本地生成代码，写库后以独立 psql 回读。再做自然语言建表、执行和目录回读。 |
| Test.cmd | 单独复测上述模型用例、P1–P4 和治理编排。20 个画像任务与 400 个会话、六页冷热各 10 次均由脚本执行。 |

每次产出的证据保存在 **run/时间戳/**。F21 检查 extension-install.log、extension-host.json、两个 parser 文件、assistant.json 和 F21-F22.json。F22 检查 model.log、ai.log、core.log、startup.json、F21-F22.json、network.jsonl 和 offline-result.json。网络证据记录活动物理网卡、默认路由及应用进程 TCP 采样，不改变系统网络设置。仅在新电脑或洁净快照完成断网首装后，登记 F21 的移植结论。保留两次机器记录可证明移植与重启复用。

模型服务仅监听 127.0.0.1:19111，AI 与产品分别使用本机 18111、13111。默认加载包内 Qwen2.5-Coder-3B-Instruct Q4_K_M GGUF，由 llama.cpp CPU 后端提供服务。编辑器、VSIX、运行时、模型权重、模型许可和 Docker/WSL 安装介质均已随包提供。软件源与哈希位于 offline/sources.json 和 manifest.json。复测可使用 tools/fixtures 中的六类文档、建表样本与质检 SQL，volume.zip 提供 3 万、10 万、100 万、2000 万行四档数据和真值清单。

随主包直接启动 PostgreSQL 和 Neo4j；Sources.cmd 通过第二卷提供另外三种引擎。两份 ZIP 均小于 4 GiB，可分别拷入 FAT32 介质。五库复测使用各自镜像内的数据库版本及许可。首次使用受系统策略管理的电脑时，WSL、虚拟化和 Docker Desktop 须能正常启用。启动和网络隔离在目标 Windows 的实测以本机生成的回执为准。
