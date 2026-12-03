# 服务器部署

把红创智能问数部署到一台 Linux 服务器 (Docker + docker-compose v2)。全部服务跑在容器里, 服务器上不需要 Java / Python / Node。

| 容器 | 镜像 | 说明 |
|------|------|------|
| web | nginx:1.27-alpine | 唯一对外的端口 (默认 3300): 压缩静态资源, 问数事件流不缓冲 |
| core | eclipse-temurin:21-jre-alpine | Core (`app/askdata-standalone.jar`, JDK 21 编译) |
| ai | smart-data-ai (在服务器上构建, 基于 python:3.11-slim-bullseye) | AI Plane, 依赖从清华 PyPI 镜像安装, 向量模型从 hf-mirror 下载 |
| pg | pgvector/pgvector:pg16 | 元数据库 `askdata` + Demo ERP 库 `demo_erp` + Demo QMS 库 `demo_qms` |
| mysql | mysql:8.4 | Demo MES 库 `demo_mes` |

旧版部署使用 MariaDB 的 `data/mysql`，不能直接作为 MySQL 8 数据目录。升级前需备份并通过 SQL 导出/导入迁移业务数据；安装脚本不会删除旧目录，并在发现旧目录时停止。请核对迁移后的数据及账号后，手动创建 `config/mysql8-migration-verified` 再切换服务。

## 部署 / 升级

在开发机上 (需要能 `ssh <主机>`):

```bash
(cd apps/core && clojure -T:build all)          # 构建 Core (含前端)
tools/deploy/push.sh gpu /mnt/smart-data         # 上传并在服务器上运行 bin/install.sh
```

`install.sh` 可重复执行: 首次会生成密钥 (`.env`)、导入 Demo 数据、写入语义模型, 并把 4 个 Demo 账号改成随机密码
(`config/accounts.txt`); 以后再运行只更新程序, 数据与密钥不变。

安装脚本会在 QMS 库不存在时先导入临时库并授权，再重命名为 `demo_qms`；已有同名库不会覆盖。AI 镜像构建时预装与 DuckDB 版本匹配的 PostgreSQL 和 MySQL 扩展，避免容器重建后的首个跨源请求在线下载扩展；构建镜像仍需要网络或已准备的依赖，离线现场应提前携带并验证完整镜像及模型文件。多个部署共用机器时，应为每个部署设置独立 `COMPOSE_PROJECT_NAME`、`SMARTDATA_AI_IMAGE`、`WEB_PORT` 和目录；这些设置在首次生成的 `.env` 中保存。macOS 自带 rsync 不支持该脚本的权限参数时，可设置 `RSYNC=/opt/homebrew/bin/rsync` 使用新版 rsync。

### 老版本 Docker (如 18.03) 的两个坑

1. 拉取新镜像报 `missing signature key` (不认识 OCI 格式的镜像清单): `bin/regpull.py` 直接从 `docker.m.daocloud.io`
   下载镜像各层, 组装成老 Docker 能 `docker load` 的格式, `install.sh` 会自动调用。
2. 老 Docker 的默认 seccomp 规则不认识 clone3 / statx / faccessat2 等新系统调用, 直接返回 EPERM, 新镜像里的程序
   因此无法创建线程 (`can't start new thread`、JVM `pthread_create failed (EPERM)`) 或查看文件 (`ls: Operation not permitted`)。
   `seccomp-compat.json` 改为 “默认放行 + 拦截 Docker 默认规则里的危险调用” (挂载、内核模块、ptrace、setns 等),
   新调用交给内核处理 (旧内核返回 ENOSYS, 程序自动回退)。compose 里每个服务都使用它。
   构建 AI Plane 镜像时用不了这个规则, 所以基础镜像选了 glibc 较老的 python:3.11-slim-bullseye。
   升级到 Docker 20.10.10+ 后可以去掉这些限制。

## 目录 (服务器)

```
/mnt/smart-data/
  docker-compose.yml  nginx.conf  .env (密钥, 仅 root 可读)
  config/llm.env      大模型配置 (仅 root 可读; 用 set-llm-key 写入)
  config/accounts.txt 账号与密码 (仅 root 可读)
  app/  ai/  demo/    程序与 Demo 数据
  data/pg  data/mysql8  data/models   数据库与向量模型
  bin/smartdata.sh    运维命令
```

## 运维

```bash
/mnt/smart-data/bin/smartdata.sh status          # 状态
/mnt/smart-data/bin/smartdata.sh logs core       # 日志 (web core ai pg mysql)
/mnt/smart-data/bin/smartdata.sh restart         # 重启
/mnt/smart-data/bin/smartdata.sh backup          # 备份元数据库
ssh -t gpu /mnt/smart-data/bin/smartdata.sh set-llm-key   # 启用 DeepSeek: key 在服务器上隐藏输入, 不经过任何第三方
```

容器设置了 `restart: unless-stopped`, 服务器重启或进程崩溃后自动恢复。`smartdata.sh restore backups/<文件>` 会先在临时数据库完整导入并检查核心表，失败时不切换原库。预演通过后停止 Core 和 AI，备份当前库，再切换数据库；切换前的原库以命令输出的 `askdata_previous_...` 名称保留且禁止连接。切换后服务启动或健康检查失败时命令返回非零并保留原库供排查和回退；通过健康检查也不代表业务数据已逐项核验。备份文件仅包含元数据库，不包含业务源、配置、密钥或模型文件。保留原库会占用磁盘，应在确认恢复结果和备份后按现场数据保留制度管理。

需要回退时，在部署目录记录命令输出的原库名，停止 Core 和 AI。用下面命令将当前恢复库保留为另一个**尚不存在**的名称，并将原库名替换为输出的实际名称（仅允许使用输出的字母、数字和下划线）：

```bash
docker-compose stop core ai
docker-compose exec -T pg psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres \
  -c 'ALTER DATABASE askdata ALLOW_CONNECTIONS false' \
  -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='askdata' AND pid <> pg_backend_pid()" \
  -c 'ALTER DATABASE askdata RENAME TO askdata_failed_restore' \
  -c 'ALTER DATABASE askdata_previous_替换为实际名称 RENAME TO askdata' \
  -c 'ALTER DATABASE askdata ALLOW_CONNECTIONS true'
docker-compose up -d ai core
bin/smartdata.sh status
```

每一步均须成功后才执行下一步；如中断，先检查 `pg_database` 中的实际数据库名及连接状态，再继续，避免覆盖数据。nginx 对登录接口限速 (同一 IP 每分钟 10 次, 突发 20 次, 超出返回 429)。

## 部署后测试

在开发机上 (账号文件即服务器上的 `config/accounts.txt`):

```bash
python3 tools/deploy/smoke.py http://<服务器>:3300 accounts.txt --kb demo/kb     # 接口冒烟 (13 项)
python3 tools/deploy/load.py  http://<服务器>:3300 accounts.txt --sessions 20    # 并发问数
python3 tools/e2e_roles_flow.py --base http://<服务器>:3300 --accounts accounts.txt --out /tmp/e2e   # 四个角色完整旅程
```

角色旅程会上传资料、发布版本、导入评测用例, 在正式环境上跑之前先 `smartdata.sh backup`, 跑完用 `restore` 还原。
