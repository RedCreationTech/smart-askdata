# Windows 源码安装与验收

适用于 Windows x64 笔记本。首次联网从 Git 构建智治引擎，下载五个数据库镜像、Windows CPU 推理程序和模型。日后在这台电脑上可以断网启动。整条路径只需要这个仓库及上游下载源，原来三个现场 ZIP 可以留在移动硬盘上。

## 交给 Windows 端 AI 的指令

> 在这台 Windows x64 电脑上用当前仓库安装智治引擎。先读 tools/windows/README.md，记录 Git 提交号，检查磁盘、WSL 2、Docker Linux 引擎和端口。联网运行 Install.ps1，完成后从仓库启动应用，保持服务窗口打开，在另一个终端运行 verify。核对五个数据源都执行了连接查询、应用返回的模型是 qwen3.6-35b-a3b-iq2-xxs，并用独立 SQL 核对新建表的字段和主键。告诉我网页地址、登录方式、证据目录，以及这台电脑上五库启动后的可用内存和实际生成耗时。需要我确认 UAC、Docker 首次使用条款或重启时说明当前步骤。保留已有数据库卷。

## 1. 克隆并检查本机

在 Windows PowerShell 执行。私有仓库使用本人已有的 GitHub 权限登录。

若干净电脑还没有 Git，可先运行 `winget install --exact --id Git.Git`，安装后重新打开 PowerShell。

```powershell
git clone https://github.com/RedCreationTech/smart-askdata.git
cd smart-askdata
git rev-parse HEAD
wsl --version
Get-PSDrive -PSProvider FileSystem | Select-Object Name,Free
Get-CimInstance Win32_OperatingSystem | Select-Object @{n='FreeGiB';e={[math]::Round($_.FreePhysicalMemory/1MB,2)}}
```

建议放在内置 SSD。三个 GGUF 文件共 **13.71 GB**，还需容纳数据库镜像、Docker 构建缓存、Python 包和数据卷。建议项目盘与 Docker 数据盘合计预留约 **45 GiB**，若分盘请分别检查剩余空间。32 GB 小新 Pro 16 使用 CPU 推理，Iris Xe 共享显存取自系统内存。模型按请求加载，一次只驻留一个。

首次使用 WSL 2 的机器，在**管理员 PowerShell** 运行下面的命令，按 Windows 提示重启，再回到仓库目录。Docker Desktop 使用 Linux 容器，应用和推理程序直接运行在 Windows，安装无需配置 Ubuntu 开发环境。硬件虚拟化开关可在任务管理器的 CPU 页查看。[Microsoft WSL 安装说明](https://learn.microsoft.com/windows/wsl/install) · [Docker Desktop Windows 安装说明](https://docs.docker.com/desktop/setup/install/windows-install/)

```powershell
wsl --install --no-distribution
wsl --update
```

## 2. 联网安装

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\windows\Install.ps1
```

脚本通过 WinGet 准备 x64 Python 3.12、Temurin JDK 21、VC++ 运行库和 Docker Desktop。首次启动 Docker Desktop 时完成本机确认，等 Linux 引擎就绪。如果安装器要求重启或刷新 PATH，重新打开 PowerShell，进入同一仓库再执行上面的命令。

安装程序用 Docker 构建当前源码的前端和 Core JAR，安装仓库内的 Python AI 服务，预取 DuckDB 的 PostgreSQL、MySQL 扩展，生成离线编辑器插件。数据库镜像按 Linux amd64 摘要锁定。推理引擎使用 llama.cpp b12939。下载 Qwen3.6、Qwen3-VL 及视觉投影后逐文件校验字节数和 SHA-256。中断后重跑安装，已校验的模型可以复用。[五库配置](compose.yml) · [推理引擎来源与校验值](../field/offline_media.json) · [模型固定版本与校验值](../field/qwen_addon/models.json)

已装齐系统工具的 AI 也可直接执行 `py -3.12 -X utf8 tools\windows\field.py install`。安装完成标志是 `var\windows\installed.json`，含源码提交号和实际 JAR 的 SHA-256。已有模型权重可以按清单中的原文件名放到 `var\windows\offline\qwen-models`，然后运行安装完成校验。

网络受限的单位可将 `HF_ENDPOINT` 指向支持 Hugging Face 固定版本下载协议的内网镜像。安装程序仍按仓库清单验证三个文件，重试时会复用已有文件和未完成的下载。

## 3. 启动并登录

可在此时断网。保持 Docker Desktop Linux 引擎运行，在仓库目录运行启动命令。

```powershell
py -3.12 -X utf8 tools\windows\field.py start
```

首次启动在专用元数据库中建立产品表、演示账号、五个数据源和一份质检样例。PostgreSQL 的 `field_bench.inspection_sample` 初始有 3 条记录，`qty` 合计 40。每次启动都会通过产品接口逐库验证连接，并检查 AI 服务所用的模型名。看到“五库已连通，本地模型已登记”后，保持此窗口打开。浏览器访问 **http://127.0.0.1:13111**，本机演示账号为 **admin / demo123**。

| 服务 | 本机回环地址 / 端口 | 核对位置 |
| --- | --- | --- |
| 智治引擎页面及 Core | 13111 | 浏览器首页，`/api/health` |
| Python AI 服务 | 18111 | `/internal/v1/health` 的 `llm` |
| llama.cpp 本地推理 | 19111 | 应用使用 `http://127.0.0.1:19111/v1` |
| PostgreSQL、MySQL | 56432、58406 | 数据源 `eam`、`wms` |
| 达梦 DM8、人大金仓 KingbaseES | 58436、58421 | 数据源 `lims_ddl`、`srm` |
| Neo4j | 57689 | 数据源 `kg` |

启动配置将本机访问凭据传给 AI 和推理进程。文本模型标识是 `qwen3.6-35b-a3b-iq2-xxs`。视觉模型 `qwen3-vl-4b-instruct-q4-k-m` 也已配置，可在需要时加载。日常运行所需的模型、扩展、应用与配置都存放在本机。

## 4. 从产品验证 Qwen3.6 和写库

在**第二个 PowerShell** 进入同一仓库，运行验收命令。

```powershell
py -3.12 -X utf8 tools\windows\field.py verify
```

验证程序会以业务页面使用的产品 API 登录，检查这五个指定的数据库连接，在 `eam` 发起一条自然语言建表请求，并依次执行预检、确认写库和 PostgreSQL 独立查询。每次使用新的表名。CPU 首次生成可能需要几分钟，记录会保留实际耗时。

同时验证视觉模型时运行 `py -3.12 -X utf8 tools\windows\field.py verify --vision`。程序现场生成带随机批次号和数量的图片，核对识别结果，卸载视觉模型，再执行 Qwen3.6 建表。原图、回执和可打开的对照页在同一目录的 `inspection.png`、`vision.json`、`vision.html`。

| 本次 `var\windows\runs\verify-*` 下的文件 | 通过条件 |
| --- | --- |
| `five-databases.json` | 五个数据源均有 `ok: true`，记录驱动返回的版本、往返耗时 |
| `text.json` | `model_receipt.source` 为 `intent`、`model_receipt.model` 为 Qwen3.6 的完整标识，`passed` 为真。独立 SQL 查到 `batch_id varchar(20)` 主键和非空整型 `qty` |
| `result.json` | 总体 `passed` 为真。包含构建版本和五库在线、推理前的可用物理内存。单次建模生成耗时在 `text.json` 的 `draft_seconds` |

现场用网页演示，可从 **智能建表 → 自然语言描述** 选 PostgreSQL，使用新的英文表名并提出同样的字段要求。点击 **生成建表语句**，查看“大模型生成”后的模型名，再点 **预检、确认执行**，展示“回读校验通过”。点击 **数据源** 可逐库测试连接和采集表结构。

如需启用本机编辑器助手，在已安装 VS Code 的电脑运行 `code --install-extension .\var\windows\offline\assistant.vsix`。从仓库的 `tools\field\fixtures\离线助手` 打开样本，在命令面板运行“智治：从当前样本生成解析代码”，再运行“智治：对当前代码执行沙箱试跑”。

本次源码安装的证据对应当前 Git 版本。赛事冻结版的 F21–F22、P1–P4 有单独的数据、采样口径和留证步骤。[冻结版现场操作清单](../field/现场操作清单.html) · [模型包现场操作方法](../field/qwen_addon/现场操作.md)

2026 年 12 月 8 日在 Mac 上从干净源码构建了生产 JAR，使用五个全新的 Linux x64 数据库卷跑通了这条业务链路。五库在线时，Qwen3.6 一次生成通过，独立 SQL 查到指定的两个字段和主键。本轮使用 Mac Metal 加速。Windows CPU 的耗时由现场的 `text.json` 记录。[本轮五库版本、模型回执和 SQL 回读](../../docs/acceptance/现场赛冲刺/Windows源码安装路径-Mac联调.json)

## 5. 停止、更新与排错

- 停止时，在 `start` 窗口按 **Ctrl+C** 关闭应用和推理进程。然后执行 `py -3.12 -X utf8 tools\windows\field.py stop` 暂停五库。后续再执行 `start` 即可复用卷。
- 更新时先退出 `start`，执行 `git pull --ff-only`，联网重跑安装，再启动和验证。保留整个 `var\windows` 目录。随机生成的本机连接凭据与数据库卷配套，文件是 `var\windows\private.json`。该目录受 Git 忽略。
- 如果提示端口冲突，运行 `Get-NetTCPConnection -State Listen` 检查上表中的端口。旧的 ZIP 部署使用相同端口，先通过其启动窗口及配套停止脚本退出。源码版使用独立的 `zhizhi-source` Docker 项目和数据卷。
- 数据库未就绪时用 `docker ps -a --filter label=com.docker.compose.project=zhizhi-source` 找到对应容器，再运行 `docker logs --tail 80 <容器名>`。Core、AI、模型和首次播种日志在 `var\windows\runs\start-*`。如 Windows 提示找不到运行库，检查 x64 VC++ 运行库安装结果。
- 推理未成功时看同目录的 `model.log`、`ai.log`，并看任务管理器中**五库运行后**的可用内存。关闭其他高占用程序后重试。首次安装需要能访问 Docker Hub、GitHub、Hugging Face、PyPI、Maven/Clojars 和 npm。构建或下载失败时，安装程序会以非零状态退出，可以从同一目录重试。
