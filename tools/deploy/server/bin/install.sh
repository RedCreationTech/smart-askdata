#!/bin/bash
# 首次安装与升级 (可重复执行, 已完成的步骤会跳过)。由 tools/deploy/push.sh 在上传后调用, 也可以在服务器上直接运行:
#   bash /mnt/smart-data/bin/install.sh
# 步骤: 生成密钥 → 载入基础镜像 → 构建 AI Plane 镜像 → 启动数据库 (首次导入 Demo 数据) → 启动 AI Plane
#       → 首次写入 Demo 语义模型与账号 → 启动 Core 与 web → 首次把 Demo 账号改成随机密码 → 对外开放端口
set -euo pipefail
cd "$(dirname "$0")/.."
BASE=$(pwd)
AI_IMAGE=${SMARTDATA_AI_IMAGE:-smart-data-ai:latest}
say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m ✓ \033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m ✗ \033[0m %s\n' "$*" >&2; exit 1; }
dc()   { docker-compose "$@"; }
rnd()  { python3 -c "import secrets; print(secrets.token_hex($1))"; }

[ -f app/askdata-standalone.jar ] || die "缺少 app/askdata-standalone.jar (先在开发机运行 tools/deploy/push.sh)"
[ -f demo/out/erp_data.sql ] || die "缺少 demo/out/*.sql (先在开发机运行 python3 demo/generate.py 再 push)"
if [ -d data/mysql ] && [ -n "$(ls -A data/mysql 2>/dev/null)" ] && [ ! -f config/mysql8-migration-verified ]; then
  die "发现旧 MariaDB 数据目录 data/mysql。请先备份、导出并导入 MySQL 8，核对数据和账号后创建 config/mysql8-migration-verified；安装程序不会复用或删除旧目录。"
fi
mkdir -p data/pg data/mysql8 data/models logs config .cache

# ---------------------------------------------------------------- 1. 密钥 (只生成一次)
if [ ! -f .env ]; then
  say "生成密钥 (.env, 只有 root 可读)"
  ( umask 077
    cat > .env <<EOF
# 由 install.sh 生成; 改了之后运行 bin/smartdata.sh restart
WEB_BIND=127.0.0.1
WEB_PORT=${WEB_PORT:-3300}
COMPOSE_PROJECT_NAME=${COMPOSE_PROJECT_NAME:-smart-data}
SMARTDATA_AI_IMAGE=${AI_IMAGE}
PG_SUPER_PASSWORD=$(rnd 16)
ASKDATA_DB_PASSWORD=$(rnd 16)
RO_PASSWORD=$(rnd 16)
MYSQL_ROOT_PASSWORD=$(rnd 16)
AI_PLANE_TOKEN=$(rnd 24)
PLAN_SIGNING_KEY=$(rnd 32)
COOKIE_SECRET=$(rnd 8)
ASKDATA_MASTER_KEY=$(python3 -c "import base64, secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())")
# Demo 数据的基准日: “今年”“上个月” 按这一天算 (Demo 数据截止 2026-09-22)
ASKDATA_AS_OF=2026-09-23
EOF
  )
fi
if [ ! -f config/llm.env ]; then
  ( umask 077
    cat > config/llm.env <<'EOF'
# 大模型配置。不要手工编辑: 运行 bin/smartdata.sh set-llm-key 输入 DeepSeek key (输入时不显示) 并重启 AI Plane。
# 为空 = 规则模式。
EOF
  )
fi
chmod 600 .env config/llm.env
set -a; . ./.env; set +a
AI_IMAGE=${SMARTDATA_AI_IMAGE:-smart-data-ai:latest}

# ---------------------------------------------------------------- 2. 基础镜像
missing=()
for img in pgvector/pgvector:pg16 mysql:8.4 python:3.11-slim-bullseye eclipse-temurin:21-jre-alpine nginx:1.27-alpine; do
  docker image inspect "$img" >/dev/null 2>&1 || { case $img in */*) missing+=("$img") ;; *) missing+=("library/$img") ;; esac; }
done
if [ ${#missing[@]} -gt 0 ]; then
  say "载入基础镜像 (经 docker.m.daocloud.io): ${missing[*]}"
  python3 bin/regpull.py --cache "$BASE/.cache/regpull" "${missing[@]}"
fi
ok "基础镜像已就绪"

# ---------------------------------------------------------------- 3. AI Plane 镜像
if [ "${SKIP_AI_BUILD:-0}" = 1 ] && docker image inspect "$AI_IMAGE" >/dev/null 2>&1; then
  ok "跳过构建, 使用已有镜像 $AI_IMAGE (SKIP_AI_BUILD=1)"
else
say "构建 AI Plane 镜像 (依赖没变化时很快)"
docker build --build-arg PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}" -t "$AI_IMAGE" ai > logs/build-ai.log 2>&1 || { tail -n 30 logs/build-ai.log; die "AI Plane 镜像构建失败 (完整日志 logs/build-ai.log)"; }
ok "$AI_IMAGE"
fi

# ---------------------------------------------------------------- 4. 数据库
say "启动数据库 (首次会导入 Demo ERP / MES 数据)"
dc up -d --wait pg mysql
ok "PostgreSQL 与 MySQL 已就绪"

# 旧部署可能尚无 QMS。先导入专用临时库并完成授权，再重命名；不覆盖已有数据库。
qms_exists=$(dc exec -T pg psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres -Atqc "SELECT count(*) FROM pg_database WHERE datname='demo_qms'")
if [ "$qms_exists" = 0 ]; then
  say "初始化 Demo QMS 数据库"
  qms_stage="demo_qms_seed_$$_${RANDOM}"
  dc exec -T pg psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres -c "CREATE DATABASE ${qms_stage}" >/dev/null
  if ! cat demo/qms_schema.sql demo/out/qms_data.sql | dc exec -T pg psql -q -X -v ON_ERROR_STOP=1 -U postgres -d "$qms_stage" >/dev/null ||
     ! dc exec -T pg psql -X -v ON_ERROR_STOP=1 -U postgres -d "$qms_stage" -c "GRANT CONNECT ON DATABASE ${qms_stage} TO askdata_ro" -c 'GRANT USAGE ON SCHEMA public TO askdata_ro' -c 'GRANT SELECT ON ALL TABLES IN SCHEMA public TO askdata_ro' >/dev/null ||
     ! dc exec -T pg psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres -c "ALTER DATABASE ${qms_stage} RENAME TO demo_qms" >/dev/null; then
    dc exec -T pg psql -X -U postgres -d postgres -c "DROP DATABASE ${qms_stage} WITH (FORCE)" >/dev/null 2>&1 || true
    die "QMS 初始化失败，未覆盖已有数据库"
  fi
  ok "Demo QMS 已就绪"
fi

# ---------------------------------------------------------------- 5. AI Plane
say "启动 AI Plane (首次会下载向量模型, 约 90 MB)"
dc up -d --wait ai || { dc logs --tail 40 ai; die "AI Plane 没有就绪"; }
ok "AI Plane: $(dc exec -T ai python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8100/internal/v1/health').read().decode())")"

# ---------------------------------------------------------------- 6. Demo 语义模型与账号 (首次)
psql_meta() { dc exec -T pg psql -X -tA -U postgres -d askdata -c "$1"; }
seeded=$(psql_meta "SELECT count(*) FROM askdata.model_release" 2>/dev/null || echo 0)
if [ "${seeded:-0}" = 0 ]; then
  say "首次启动 Core: 建表并写入 Demo 语义模型与账号"
  # 数据源清单声明在 demo/semantic_model.json ({{变量}}), 这里按容器内的地址渲染;
  # 这台机器上没有的源 (靶实例/QMS/图谱) 用 --only 去掉, 权限段里的授权一并过滤。
  PG_HOST=pg PG_PORT=5432 MYSQL_HOST=mariadb MYSQL_PORT=3306 \
    python3 demo/render_model.py --only erp,mes --out demo/semantic_model.server.json \
    || die "渲染 Demo 语义模型失败"
  dc run --rm --no-deps -e PORT=3999 -e NREPL_PORT=7999 core \
    java -Xmx1g -Dfile.encoding=UTF-8 -cp /app/askdata-standalone.jar clojure.main \
    -e "(do ((requiring-resolve 'hongchuang.askdata.seed/run) {:file \"/demo/semantic_model.server.json\" :profile :prod}) (shutdown-agents) (System/exit 0))" \
    > logs/seed.log 2>&1 || { tail -n 40 logs/seed.log; die "写入 Demo 数据失败 (logs/seed.log)"; }
  # Demo 语义模型里的数据源地址是开发机的, 改成容器内的地址 (数据源页显示用; 实际连接走 AI Plane 的配置)
  psql_meta "UPDATE askdata.datasource SET conn = conn || jsonb_build_object('host','pg','port',5432,'database','demo_erp') WHERE code = 'erp'" >/dev/null
  ok "Demo 语义模型与账号已写入"
fi
# 升级时元数据库可能已初始化，MES 地址也要切换到新的 MySQL 服务。
psql_meta "UPDATE askdata.datasource SET conn = conn || jsonb_build_object('host','mysql','port',3306,'database','demo_mes') WHERE code = 'mes'" >/dev/null
psql_meta "UPDATE askdata.datasource SET conn = conn || jsonb_build_object('host','pg','port',5432,'database','demo_qms') WHERE code = 'qms'" >/dev/null

# ---------------------------------------------------------------- 7. Core 与 web
say "启动 Core 与 web (nginx)"
dc up -d --force-recreate core web      # 重建容器: 升级后使用新的 jar 与 nginx 配置
for i in $(seq 1 90); do
  curl -fsS -m 3 "http://127.0.0.1:${WEB_PORT}/api/health" >/dev/null 2>&1 && break
  [ "$i" = 90 ] && { dc logs --tail 40 core; die "Core 在 3 分钟内没有就绪"; }
  sleep 2
done
ok "Core 已就绪 (本机 http://127.0.0.1:${WEB_PORT})"

# ---------------------------------------------------------------- 8. Demo 账号改为随机密码 (首次)
if [ ! -f config/accounts.txt ]; then
  say "把 Demo 账号 (admin / lisi / zhangwei / qa_wang) 改成随机密码"
  ( umask 077; python3 bin/set_passwords.py "http://127.0.0.1:${WEB_PORT}" config/accounts.txt )
  ok "新密码保存在 $BASE/config/accounts.txt (只有 root 可读)"
fi

# ---------------------------------------------------------------- 9. 对外开放
if [ "${EXPOSE:-1}" = 1 ] && [ "$WEB_BIND" != "0.0.0.0" ]; then
  say "对外开放端口 ${WEB_PORT}"
  sed -i 's/^WEB_BIND=.*/WEB_BIND=0.0.0.0/' .env
  WEB_BIND=0.0.0.0 dc up -d web
fi
dc ps
echo
if [ "$WEB_BIND" = "0.0.0.0" ]; then
  ok "部署完成: http://<服务器 IP>:${WEB_PORT}"
else
  ok "部署完成: http://${WEB_BIND}:${WEB_PORT}（仅该绑定地址可访问）"
fi
echo "    账号密码: cat $BASE/config/accounts.txt"
echo "    运维:     $BASE/bin/smartdata.sh status | logs [服务] | restart [服务] | set-llm-key | backup"
