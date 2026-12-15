# 本地运行的公共配置与工具函数 (被 up.sh / down.sh 引用)。所有值都可以用同名环境变量覆盖。
# 兼容 macOS 自带的 bash 3.2 (不用数组/关联数组; set -u 下空的 "$@" 写成 ${1+"$@"})。

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
LOCAL="$ROOT/tools/local"
RUN="$LOCAL/.run"                       # pid 与日志
COMPOSE_FILE="$LOCAL/compose.yml"
ZZ_COMPOSE_FILE="$LOCAL/zz-test.yml"    # 待对接数据源靶实例 (五种方言)

# ---- 端口 (数据库只绑定 127.0.0.1; 用不常见的端口, 避免和本机已有的 PostgreSQL / MySQL 冲突)
: "${PG_HOST:=127.0.0.1}"
: "${MYSQL_HOST:=127.0.0.1}"
: "${NEO4J_HOST:=127.0.0.1}"
: "${PG_PORT:=55432}"
: "${MYSQL_PORT:=53306}"
: "${NEO4J_PORT:=57687}"
: "${NEO4J_HTTP_PORT:=57474}"
: "${NEO4J_PASSWORD:=askdata-local}"
: "${CORE_PORT:=3000}"
: "${AI_PORT:=8100}"
: "${APP_NREPL_PORT:=7001}"             # Core 进程内的 nREPL, 编辑器可以连接

# ---- 待对接数据源靶实例 (zz-test.yml): 模拟客户现场的异构库, 供 指标1 (接入/采集/预览)、指标3 (方言建表)、指标4 (跨源整合) 验收
: "${ZZ_HOST:=127.0.0.1}"               # 靶实例都由 Docker 映射到本机
: "${ZZ_PG_PORT:=15432}"
: "${ZZ_MYSQL_PORT:=13306}"
: "${ZZ_NEO4J_PORT:=17687}"
: "${ZZ_NEO4J_HTTP_PORT:=17474}"
: "${ZZ_KES_PORT:=25432}"
: "${ZZ_DM_PORT:=15236}"
: "${ZZ_PASSWORD:=zztest1234}"
: "${ZZ_KES_PASSWORD:=$ZZ_PASSWORD}"
: "${ZZ_DM_RO_PASSWORD:=askdata_ro}"    # 达梦只读账号 (demo/generate_sources.py 创建, 与 seed_sources.py 的 lims 预期一致)
: "${ZZ_DB:=zz}"                        # 五个 SQL 库共用的库名/用户名 (达梦为 SYSDBA 模式, 金仓为 SYSTEM)

# ---- 数据库
: "${USE_DOCKER:=1}"                    # 0 = 使用已有的 PostgreSQL / MySQL (见上面的 PG_* / MYSQL_* 与下面的账号)
: "${PG_SUPER:=postgres}"
: "${PG_SUPER_PASSWORD:=askdata-local}"
: "${MYSQL_ROOT:=root}"
: "${MYSQL_ROOT_PASSWORD:=askdata-local}"
: "${RO_PASSWORD:=askdata_ro}"          # Demo 业务库的只读账号 (数据源 erp/mes/qms 用它连接)
: "${ASKDATA_DB:=askdata_dev}"
: "${ERP_DB:=demo_erp}"
: "${MES_DB:=demo_mes}"
: "${QMS_DB:=demo_qms}"

# ---- 应用
: "${ASKDATA_AS_OF:=2026-12-14}"        # Demo 数据的验收基准日 (“今年”“上个月”按这一天计算)
: "${PYTHON:=python3}"
VENV="$ROOT/services/ai/.venv"

# 这些值同时给 Docker、demo/render_model.py (数据源连接) 和 demo/generate_sources.py (模拟数据) 用, 必须导出
export PG_HOST MYSQL_HOST NEO4J_HOST PG_PORT MYSQL_PORT NEO4J_PORT NEO4J_HTTP_PORT NEO4J_PASSWORD
export PG_SUPER_PASSWORD MYSQL_ROOT_PASSWORD RO_PASSWORD ERP_DB MES_DB QMS_DB
export ZZ_HOST ZZ_PG_PORT ZZ_MYSQL_PORT ZZ_NEO4J_PORT ZZ_NEO4J_HTTP_PORT ZZ_KES_PORT ZZ_DM_PORT
export ZZ_PASSWORD ZZ_KES_PASSWORD ZZ_DM_RO_PASSWORD ZZ_DB

# SQLite 靶实例 (1-D2 新增数据源验证): 只是一个文件, 不需要容器
: "${ZZ_SQLITE_FILE:=$RUN/zz-sqlite.db}"
export ZZ_SQLITE_FILE

say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m ✓ \033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m ! \033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m ✗ \033[0m %s\n' "$*" >&2; exit 1; }

compose() {
  if docker compose version >/dev/null 2>&1; then
    docker compose -f "$COMPOSE_FILE" "$@"
  else
    docker-compose -f "$COMPOSE_FILE" "$@"
  fi
}

# 数据源靶实例 (zz-test.yml) 的同一套 compose 包装
zz_compose() {
  if docker compose version >/dev/null 2>&1; then
    docker compose -f "$ZZ_COMPOSE_FILE" "$@"
  else
    docker-compose -f "$ZZ_COMPOSE_FILE" "$@"
  fi
}

# pg <数据库> : 以超级用户执行 stdin 里的 SQL (Docker 里用容器内的 psql, 本机不需要装客户端)
pg() {
  if [ "$USE_DOCKER" = 1 ]; then
    compose exec -T -e PGOPTIONS='-c client_min_messages=warning' pg psql -v ON_ERROR_STOP=1 -q -X -U postgres -d "$1"
  else
    PGOPTIONS='-c client_min_messages=warning' PGPASSWORD="$PG_SUPER_PASSWORD" \
      psql -v ON_ERROR_STOP=1 -q -X -h "$PG_HOST" -p "$PG_PORT" -U "$PG_SUPER" -d "$1"
  fi
}

# pg_val <数据库> <SQL> : 取一个值
pg_val() {
  if [ "$USE_DOCKER" = 1 ]; then
    compose exec -T pg psql -X -tA -U postgres -d "$1" -c "$2"
  else
    PGPASSWORD="$PG_SUPER_PASSWORD" psql -X -tA -h "$PG_HOST" -p "$PG_PORT" -U "$PG_SUPER" -d "$1" -c "$2"
  fi
}

my_cmd() {
  if [ "$USE_DOCKER" = 1 ]; then
    compose exec -T mysql mysql --default-character-set=utf8mb4 -u"$MYSQL_ROOT" -p"$MYSQL_ROOT_PASSWORD" ${1+"$@"}
  else
    mysql --default-character-set=utf8mb4 -h "$MYSQL_HOST" -P "$MYSQL_PORT" -u"$MYSQL_ROOT" -p"$MYSQL_ROOT_PASSWORD" ${1+"$@"}
  fi
}
my()     { my_cmd ${1:+"$1"}; }            # my [数据库] : 以 root 执行 stdin 里的 SQL
my_val() { my_cmd -N -B -e "$1"; }        # my_val <SQL> : 取一个值

port_busy() { "$PYTHON" - "$1" <<'EOF'
import socket, sys
s = socket.socket()
s.settimeout(0.5)
sys.exit(0 if s.connect_ex(("127.0.0.1", int(sys.argv[1]))) == 0 else 1)
EOF
}

pid_alive() { [ -f "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null; }

stop_pid() {   # stop_pid <pid 文件> <名称>
  if pid_alive "$1"; then
    local pid; pid=$(cat "$1")
    pkill -P "$pid" 2>/dev/null || true       # 子进程 (若有) 一并停止
    kill "$pid" 2>/dev/null || true
    local i=0
    while kill -0 "$pid" 2>/dev/null && [ $i -lt 30 ]; do sleep 1; i=$((i + 1)); done
    kill -9 "$pid" 2>/dev/null || true
    ok "已停止 $2 (pid $pid)"
  fi
  rm -f "$1"
}
