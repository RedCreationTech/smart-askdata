# 服务器部署

把红创智能问数部署到一台 Linux 服务器 (Docker + docker-compose v2)。全部服务跑在容器里, 服务器上不需要 Java / Python / Node。

| 容器 | 镜像 | 说明 |
|------|------|------|
| web | nginx:1.27-alpine | 唯一对外的端口 (默认 3300): 压缩静态资源, 问数事件流不缓冲 |
| core | eclipse-temurin:21-jre-alpine | Core (`app/askdata-standalone.jar`, JDK 21 编译) |
| ai | smart-data-ai (在服务器上构建, 基于 python:3.11-slim-bullseye) | AI Plane, 依赖从清华 PyPI 镜像安装, 向量模型从 hf-mirror 下载 |
| pg | pgvector/pgvector:pg16 | 元数据库 `askdata` + Demo ERP 库 `demo_erp` |
| mariadb | mariadb:10.6-focal | Demo MES 库 `demo_mes` |

## 部署 / 升级

在开发机上 (需要能 `ssh <主机>`):

```bash
(cd apps/core && clojure -T:build all)          # 构建 Core (含前端)
tools/deploy/push.sh gpu /mnt/smart-data         # 上传并在服务器上运行 bin/install.sh
```

`install.sh` 可重复执行: 首次会生成密钥 (`.env`)、导入 Demo 数据、写入语义模型, 并把 4 个 Demo 账号改成随机密码
(`config/accounts.txt`); 以后再运行只更新程序, 数据与密钥不变。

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
  data/pg  data/mysql  data/models   数据库与向量模型
  bin/smartdata.sh    运维命令
```

## 运维

```bash
/mnt/smart-data/bin/smartdata.sh status          # 状态
/mnt/smart-data/bin/smartdata.sh logs core       # 日志 (web core ai pg mariadb)
/mnt/smart-data/bin/smartdata.sh restart         # 重启
/mnt/smart-data/bin/smartdata.sh backup          # 备份元数据库
ssh -t gpu /mnt/smart-data/bin/smartdata.sh set-llm-key   # 启用 DeepSeek: key 在服务器上隐藏输入, 不经过任何第三方
```

容器设置了 `restart: unless-stopped`, 服务器重启或进程崩溃后自动恢复。`smartdata.sh restore backups/<文件>` 用备份覆盖元数据库
(先自动备份当前数据)。nginx 对登录接口限速 (同一 IP 每分钟 10 次, 突发 20 次, 超出返回 429)。

## 部署后测试

在开发机上 (账号文件即服务器上的 `config/accounts.txt`):

```bash
python3 tools/deploy/smoke.py http://<服务器>:3300 accounts.txt --kb demo/kb     # 接口冒烟 (13 项)
python3 tools/deploy/load.py  http://<服务器>:3300 accounts.txt --sessions 20    # 并发问数
python3 tools/e2e_roles_flow.py --base http://<服务器>:3300 --accounts accounts.txt --out /tmp/e2e   # 四个角色完整旅程
```

角色旅程会上传资料、发布版本、导入评测用例, 在正式环境上跑之前先 `smartdata.sh backup`, 跑完用 `restore` 还原。
