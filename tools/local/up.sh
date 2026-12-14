#!/usr/bin/env bash
# 一键在本机运行红创智能问数 (macOS / Linux):
#   数据库 (Docker: PostgreSQL + pgvector, MySQL) + 数据源靶实例 (Docker: PG/MySQL/金仓/达梦/Neo4j) → Demo 数据 → AI Plane (Python) → 前端编译 → Core (Clojure) → 打开浏览器
#
#   tools/local/up.sh                 # 首次运行会下载依赖 (Maven / npm / pip / Docker 镜像 / 向量模型), 约 10–20 分钟
#   DEEPSEEK_API_KEY=sk-... tools/local/up.sh    # 可选: 启用大模型 (key 只放在进程环境变量里, 不写入任何文件)
#   tools/local/down.sh               # 停止 (数据保留);  down.sh --purge 连数据库一起删除
#
# 可用环境变量覆盖端口等配置, 见 tools/local/env.sh (如 CORE_PORT=3001 tools/local/up.sh)。
# 日志: tools/local/.run/{core,ai,cljs}.log
set -euo pipefail
. "$(dirname "$0")/env.sh"
cd "$ROOT"

# 本机私有配置存放在 Git 忽略的 .run 目录；显式传入的模型配置优先。
if [ -z "${DEEPSEEK_API_KEY:-}${ASKDATA_LLM_PROVIDER:-}${ASKDATA_LLM_API_KEY:-}" ] && [ -f "$RUN/llm.env" ]; then
  . "$RUN/llm.env"
fi

need() { command -v "$1" >/dev/null 2>&1 || die "缺少 $1 —— $2"; }

wait_http() {   # wait_http <url> <秒> <名称> <日志> <pid 文件>
  local i=0
  while [ $i -lt "$2" ]; do
    if [ "$(curl -s -o /dev/null -w '%{http_code}' "$1" 2>/dev/null || true)" = 200 ]; then return 0; fi
    if ! pid_alive "$5"; then
      tail -n 40 "$4" >&2
      die "$3 启动失败, 完整日志: $4"
    fi
    sleep 2; i=$((i + 2))
  done
  tail -n 40 "$4" >&2
  die "$3 在 $2 秒内没有就绪, 完整日志: $4"
}

# ---------------------------------------------------------------- 0. 环境检查
say "检查环境"
need java "请安装 JDK 21 (如 brew install --cask temurin@21)"
need clojure "请安装 Clojure CLI (brew install clojure/tools/clojure)"
need node "请安装 Node.js 20+ (如 nvm install 20)"
need npm "请安装 Node.js 20+"
need curl "请安装 curl"
need "$PYTHON" "请安装 Python 3.10+ (或设置 PYTHON=/path/to/python3)"
JAVA_LINE=$(java -version 2>&1 | grep -m1 'version "' || true)      # 可能先输出 “Picked up JAVA_TOOL_OPTIONS …”
JAVA_MAJOR=$(printf '%s' "$JAVA_LINE" | sed -E 's/.*version "([0-9]+).*/\1/')
[ "${JAVA_MAJOR:-0}" -ge 17 ] 2>/dev/null || die "需要 JDK 17+ (推荐 21), 当前: ${JAVA_LINE:-未知}"
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
  || die "需要 Python 3.10+, 当前: $("$PYTHON" --version 2>&1) (可设置 PYTHON=/path/to/python3.11)"
NODE_MAJOR=$(node -p 'process.versions.node.split(".")[0]')
[ "$NODE_MAJOR" -ge 18 ] || die "需要 Node.js 18+ (推荐 20), 当前: $(node --version)"
if [ "$USE_DOCKER" = 1 ]; then
  need docker "请安装并打开 OrbStack 或 Docker Desktop (或设置 USE_DOCKER=0 使用本机已有的 PostgreSQL / MySQL)"
  if ! docker info >/dev/null 2>&1; then
    # 装了但没开: 自动启动本机已有的 Docker 引擎 (OrbStack / Docker Desktop / colima), 最多等 3 分钟
    if command -v orb >/dev/null 2>&1 || [ -d /Applications/OrbStack.app ]; then
      say "Docker 引擎没有运行, 正在启动 OrbStack…"
      if command -v orb >/dev/null 2>&1; then (orb start >/dev/null 2>&1 &) ; else open -ga OrbStack || true; fi
    elif [ -d /Applications/Docker.app ]; then
      say "Docker 引擎没有运行, 正在启动 Docker Desktop…"
      open -ga Docker || true
    elif command -v colima >/dev/null 2>&1; then
      say "Docker 引擎没有运行, 正在启动 colima…"
      (colima start >/dev/null 2>&1 &)
    fi
    i=0
    until docker info >/dev/null 2>&1; do
      [ $i -lt 180 ] || die "Docker 没有运行: 请先打开 OrbStack / Docker Desktop (它可能在等你确认首次启动的提示), 再重新运行"
      sleep 3; i=$((i + 3))
    done
    ok "Docker 引擎已启动"
  fi
else
  need psql "USE_DOCKER=0 时需要 psql 客户端"
  need mysql "USE_DOCKER=0 时需要 mysql 客户端"
fi
ok "JDK $JAVA_MAJOR · $(clojure --version 2>/dev/null | head -1) · Node $(node --version) · $("$PYTHON" --version 2>&1)"

# 环境变量里配置了本机代理 (如 Clash 的 127.0.0.1:7890) 但代理没有运行时, 本次启动不使用它 (否则 npm / pip / 下载都会失败)
for v in http_proxy https_proxy HTTP_PROXY HTTPS_PROXY all_proxy ALL_PROXY; do
  val=$(eval "printf '%s' \"\${$v:-}\"")
  [ -n "$val" ] || continue
  hp=$(printf '%s' "$val" | sed -E 's#^[a-zA-Z0-9]+://##; s#^[^@]*@##; s#/.*$##')
  host=${hp%:*}; port=${hp##*:}
  case "$host" in
    127.0.0.1|localhost|0.0.0.0)
      if [ "$port" != "$hp" ] && ! port_busy "$port"; then
        warn "环境变量 $v 指向的代理 $host:$port 没有在运行, 本次启动不使用代理"
        unset "$v"
      fi ;;
  esac
done

# 上次运行留下的进程先停掉, 再检查端口
mkdir -p "$RUN"
stop_pid "$RUN/core.pid" "Core"
stop_pid "$RUN/ai.pid" "AI Plane"
for p in "$CORE_PORT:CORE_PORT" "$AI_PORT:AI_PORT" "$APP_NREPL_PORT:APP_NREPL_PORT"; do
  port=${p%%:*}; name=${p##*:}
  if port_busy "$port"; then die "端口 $port 已被占用 (可以换一个: $name=其他端口 tools/local/up.sh)"; fi
done

# ---------------------------------------------------------------- 1. 数据库
if [ ! -s demo/out/erp_data.sql ] || [ ! -s demo/out/mes_data.sql ] || [ ! -s demo/out/qms_data.sql ]; then
  say "生成 Demo 数据 (demo/generate.py)"
  "$PYTHON" demo/generate.py
fi

if [ "$USE_DOCKER" = 1 ]; then
  say "启动数据库 (Docker: PostgreSQL 127.0.0.1:$PG_PORT, MySQL 127.0.0.1:$MYSQL_PORT)"
  if ! compose ps --status running --services 2>/dev/null | grep -q '^pg$'; then
    port_busy "$PG_PORT" && die "端口 $PG_PORT 已被占用 (可以换一个: PG_PORT=其他端口 tools/local/up.sh)"
  fi
  if ! compose ps --status running --services 2>/dev/null | grep -q '^mysql$'; then
    port_busy "$MYSQL_PORT" && die "端口 $MYSQL_PORT 已被占用 (可以换一个: MYSQL_PORT=其他端口 tools/local/up.sh)"
  fi
  compose up -d --wait >/dev/null || die "数据库容器没有启动。若是拉取镜像失败 (pgvector/pgvector:pg16、mysql:8.4), 可以在 OrbStack / Docker Desktop 设置里配置镜像加速后重试, 或设置 USE_DOCKER=0 使用本机已有的 PostgreSQL / MySQL"

  # 待对接数据源靶实例 (五种方言): 指标1 接入/采集/预览、指标3 方言建表、指标4 跨源整合都要用到
  if [ "${SKIP_ZZ:-0}" = 1 ]; then
    warn "SKIP_ZZ=1: 未启动数据源靶实例 (zz-test), 方言兼容相关功能不可演示"
    ZZ_READY=0
  else
    say "启动数据源靶实例 (zz-test: PG :$ZZ_PG_PORT · MySQL :$ZZ_MYSQL_PORT · 金仓 :$ZZ_KES_PORT · 达梦 :$ZZ_DM_PORT · Neo4j :$ZZ_NEO4J_PORT)"
    if ! zz_compose ps --status running --services 2>/dev/null | grep -q '^dm$'; then
      for port in "$ZZ_PG_PORT" "$ZZ_MYSQL_PORT" "$ZZ_KES_PORT" "$ZZ_DM_PORT" "$ZZ_NEO4J_PORT"; do
        port_busy "$port" && die "端口 $port 已被占用 (这组端口可换: ZZ_PG_PORT / ZZ_MYSQL_PORT / ZZ_KES_PORT / ZZ_DM_PORT / ZZ_NEO4J_PORT)"
      done
    fi
    # 达梦镜像只有 amd64, Apple 芯片上走模拟层, 首次初始化库要一两分钟; 金仓镜像 ~1 GB
    # Docker 虚拟机内存紧张时 dmserver 会被杀掉而容器还活着 (进程变僵尸, 健康检查永远失败), compose 不会重启它
    if [ "$(docker inspect -f '{{.State.Health.Status}}' zz-dm-test 2>/dev/null || true)" = unhealthy ]; then
      warn "zz-dm-test 不健康 (dmserver 多半被杀掉), 重启容器"
      docker restart zz-dm-test >/dev/null
    fi
    zz_compose up -d --wait --timeout 420 >/dev/null \
      || die "数据源靶实例没有全部就绪: 用 docker compose -f $ZZ_COMPOSE_FILE ps 看哪个容器不健康, 再看 docker logs zz-kes-test / zz-dm-test"
    ZZ_READY=1
  fi
else
  say "使用本机数据库 (PostgreSQL $PG_HOST:$PG_PORT, MySQL $MYSQL_HOST:$MYSQL_PORT)"
  pg_val postgres "SELECT 1" >/dev/null || die "连不上 PostgreSQL (检查 PG_HOST / PG_PORT / PG_SUPER / PG_SUPER_PASSWORD)"
  my_val "SELECT 1" >/dev/null || die "连不上 MySQL (检查 MYSQL_HOST / MYSQL_PORT / MYSQL_ROOT / MYSQL_ROOT_PASSWORD)"
  ZZ_READY=0
fi
ok "数据库已就绪"

say "初始化数据库 (已有的不会覆盖)"
pg postgres <<SQL
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'askdata') THEN CREATE ROLE askdata LOGIN PASSWORD 'askdata'; END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'askdata_ro') THEN CREATE ROLE askdata_ro LOGIN PASSWORD '${RO_PASSWORD}'; END IF;
END \$\$;
ALTER ROLE askdata_ro SET default_transaction_read_only = on;
SQL
[ "$(pg_val postgres "SELECT count(*) FROM pg_database WHERE datname = '$ASKDATA_DB'")" = 1 ] \
  || echo "CREATE DATABASE \"$ASKDATA_DB\" OWNER askdata" | pg postgres
[ "$(pg_val postgres "SELECT count(*) FROM pg_database WHERE datname = '$ERP_DB'")" = 1 ] \
  || echo "CREATE DATABASE \"$ERP_DB\"" | pg postgres
[ "$(pg_val postgres "SELECT count(*) FROM pg_database WHERE datname = '$QMS_DB'")" = 1 ] \
  || echo "CREATE DATABASE \"$QMS_DB\"" | pg postgres
pg "$ASKDATA_DB" <<'SQL'
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
DO $$ BEGIN
  CREATE EXTENSION IF NOT EXISTS vector;
EXCEPTION WHEN OTHERS THEN
  RAISE NOTICE 'pgvector 不可用: 向量召回改用内存索引';
END $$;
SQL
if [ "$(pg_val "$ERP_DB" "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")" = 0 ]; then
  say "  导入 Demo ERP 数据 ($ERP_DB)"
  cat demo/erp_schema.sql demo/out/erp_data.sql | pg "$ERP_DB"
fi
pg "$ERP_DB" <<SQL
GRANT CONNECT ON DATABASE "$ERP_DB" TO askdata_ro;
GRANT USAGE ON SCHEMA public TO askdata_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO askdata_ro;
SQL
if [ "$(pg_val "$QMS_DB" "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")" = 0 ]; then
  say "  导入 Demo QMS 数据 ($QMS_DB)"
  cat demo/qms_schema.sql demo/out/qms_data.sql | pg "$QMS_DB"
fi
pg "$QMS_DB" <<SQL
GRANT CONNECT ON DATABASE "$QMS_DB" TO askdata_ro;
GRANT USAGE ON SCHEMA public TO askdata_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO askdata_ro;
SQL
my <<SQL
CREATE DATABASE IF NOT EXISTS \`$MES_DB\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'askdata_ro'@'%' IDENTIFIED BY '${RO_PASSWORD}';
GRANT SELECT, SHOW VIEW ON \`$MES_DB\`.* TO 'askdata_ro'@'%';
FLUSH PRIVILEGES;
SQL
if [ "$(my_val "SELECT count(*) FROM information_schema.tables WHERE table_schema = '$MES_DB'")" = 0 ]; then
  say "  导入 Demo MES 数据 ($MES_DB)"
  cat demo/mes_schema.sql demo/out/mes_data.sql | my "$MES_DB"
fi
ok "元数据库 $ASKDATA_DB · Demo ERP $ERP_DB · Demo MES $MES_DB · Demo QMS $QMS_DB"

# ---------------------------------------------------------------- 2. AI Plane (Python)
say "准备 AI Plane 的 Python 环境 (services/ai/.venv)"
[ -x "$VENV/bin/python" ] || "$PYTHON" -m venv "$VENV"
STAMP="$VENV/.askdata-installed"
if [ ! -f "$STAMP" ] || [ services/ai/pyproject.toml -nt "$STAMP" ]; then
  "$VENV/bin/python" -m pip install -q --upgrade pip
  # --prefer-binary: 某些包的最新版没有当前平台的预编译包 (如 Intel Mac 上的 cryptography 50), 选有预编译包的较新版本, 避免从源码编译
  if "$VENV/bin/python" -m pip install -q --prefer-binary -e "services/ai[dev]"; then
    rm -f "$VENV/.askdata-embed-off"
  else
    warn "依赖安装失败, 改为不安装本地向量模型 (fastembed) 再试; 向量召回会关闭, 其余功能不受影响"
    DEPS=$("$VENV/bin/python" - <<'EOF'
import re
src = open("services/ai/pyproject.toml", encoding="utf-8").read()
block = re.search(r"^dependencies\s*=\s*\[(.*?)^\]", src, re.S | re.M).group(1)
print(" ".join(d for d in re.findall(r'"([^"]+)"', block) if not d.startswith("fastembed")))
EOF
)
    # shellcheck disable=SC2086
    "$VENV/bin/python" -m pip install -q --prefer-binary $DEPS pytest reportlab
    "$VENV/bin/python" -m pip install -q --no-deps -e services/ai
    touch "$VENV/.askdata-embed-off"
  fi
  touch "$STAMP"
fi
if [ -f "$VENV/.askdata-embed-off" ]; then
  export ASKDATA_EMBED=off
elif [ -z "${HF_ENDPOINT:-}" ] && ! curl -s -m 5 -o /dev/null https://huggingface.co 2>/dev/null; then
  export HF_ENDPOINT=https://hf-mirror.com      # 首次下载向量模型 (约 90 MB): 访问不了 Hugging Face 时用国内镜像
fi
ok "Python 依赖已安装"

# 靶实例测试数据: 5 个方言库各 10+ 张表 (达梦/金仓走真实方言 DDL), 另含 SQLite 与达梦只读账号。
# 幂等: 已存在的表跳过, 达梦只读授权每次补一遍。
if [ "$USE_DOCKER" = 1 ] && [ "${SKIP_ZZ:-0}" != 1 ]; then
  say "灌入数据源靶实例测试数据 (demo/generate_sources.py, 首次约 1–3 分钟)"
  "$VENV/bin/python" demo/generate_sources.py || die "靶实例数据初始化失败 (可 SKIP_ZZ=1 跳过)"
  ok "靶实例测试数据就绪 (eam/wms/lims/srm/trace + SQLite)"
fi

say "初始化 Demo 图数据 (Neo4j :$NEO4J_PORT)"
if NEO4J_URI="bolt://127.0.0.1:$NEO4J_PORT" NEO4J_USER=neo4j NEO4J_PASSWORD="$NEO4J_PASSWORD" \
   "$VENV/bin/python" demo/generate_graph.py > "$RUN/graph.log" 2>&1; then
  ok "$(tail -n 1 "$RUN/graph.log")"
else
  warn "图数据初始化失败 (Neo4j 未就绪?), 详见 $RUN/graph.log"
fi

export AI_PLANE_TOKEN="${AI_PLANE_TOKEN:-dev-ai-plane-token}"
export PLAN_SIGNING_KEY="${PLAN_SIGNING_KEY:-dev-plan-signing-key-change-me}"
export ASKDATA_AS_OF
export ASKDATA_META_DSN="host=127.0.0.1 port=$PG_PORT dbname=$ASKDATA_DB user=askdata password=askdata"
# 开发/测试覆盖: AI Plane 优先读这个环境变量, 没有的源再从元数据库 askdata.datasource 取 (密码是加密存的)。
# 值全部来自 env.sh 的同一批变量, 与 demo/semantic_model.json 渲染出来的连接一致; 六个靶库 (eam/wms/lims/srm/trace/hr) 只写在模型里。
# 达梦没有可用的 Python 驱动: AI Plane 的达梦连接器把语句代理给 Core 的 JVM JDBC 驱动 (askdata.connectors.jdbc_proxy)
export ASKDATA_CORE_URL="http://127.0.0.1:${CORE_PORT:-3000}"
export ASKDATA_DATASOURCES="{\"erp\":{\"type\":\"postgresql\",\"host\":\"$PG_HOST\",\"port\":$PG_PORT,\"database\":\"$ERP_DB\",\"user\":\"askdata_ro\",\"password\":\"$RO_PASSWORD\"},\"mes\":{\"type\":\"mysql\",\"host\":\"$MYSQL_HOST\",\"port\":$MYSQL_PORT,\"database\":\"$MES_DB\",\"user\":\"askdata_ro\",\"password\":\"$RO_PASSWORD\"},\"qms\":{\"type\":\"postgresql\",\"host\":\"$PG_HOST\",\"port\":$PG_PORT,\"database\":\"$QMS_DB\",\"user\":\"askdata_ro\",\"password\":\"$RO_PASSWORD\"},\"kg\":{\"type\":\"neo4j\",\"host\":\"$NEO4J_HOST\",\"port\":$NEO4J_PORT,\"user\":\"neo4j\",\"password\":\"$NEO4J_PASSWORD\"}}"
if [ -n "${DEEPSEEK_API_KEY:-}" ] && [ -z "${ASKDATA_LLM_PROVIDER:-}" ]; then
  export ASKDATA_LLM_PROVIDER=openai ASKDATA_LLM_BASE_URL=https://api.deepseek.com/v1 ASKDATA_LLM_MODEL=deepseek-chat
  export ASKDATA_LLM_API_KEY="$DEEPSEEK_API_KEY"
fi

say "准备 4-C1 万行级基准表 (独立于业务演示表, 幂等)"
PG_SUPER_PASSWORD="$PG_SUPER_PASSWORD" MYSQL_ROOT_PASSWORD="$MYSQL_ROOT_PASSWORD" \
  "$VENV/bin/python" "$ROOT/tools/seed_perf_volume.py"
ok "4-C1 基准表就绪"

say "启动 AI Plane (127.0.0.1:$AI_PORT)"
# 注意: cd 与 nohup 分开写 (cd x && nohup … & 会把整个列表放到子 shell 里, $! 就不是 uvicorn 的 pid)
(cd services/ai || exit 1; nohup "$VENV/bin/python" -m uvicorn askdata.app:app --host 127.0.0.1 --port "$AI_PORT" \
   > "$RUN/ai.log" 2>&1 & echo $! > "$RUN/ai.pid")
# 首次健康检查会加载 (必要时下载) 向量模型
wait_http "http://127.0.0.1:$AI_PORT/internal/v1/health" 600 "AI Plane" "$RUN/ai.log" "$RUN/ai.pid"
AI_HEALTH=$(curl -s "http://127.0.0.1:$AI_PORT/internal/v1/health")
ok "AI Plane 已启动: $AI_HEALTH"

# ---------------------------------------------------------------- 3. 前端
say "编译前端 (shadow-cljs, 首次需要下载依赖)"
cd "$ROOT/apps/core"
if [ ! -d node_modules ] || [ package.json -nt node_modules ]; then
  npm install --no-audit --no-fund --loglevel=error
  touch node_modules
fi
# :dev 加载 resources/public；构建 app 与实际提供的静态资源使用同一目录。
if ! npx shadow-cljs compile app > "$RUN/cljs.log" 2>&1; then
  tail -n 30 "$RUN/cljs.log" >&2
  die "前端编译失败, 完整日志: $RUN/cljs.log"
fi
ok "前端已编译"

# ---------------------------------------------------------------- 4. Core (Clojure)
# (上一步编译前端时 cd 到了 apps/core, 这里的路径都写成绝对路径)
say "渲染 Demo 语义模型的数据源连接 (demo/render_model.py)"
MODEL="$RUN/semantic_model.json"
"$PYTHON" "$ROOT/demo/render_model.py" --out "$MODEL" || die "数据源连接渲染失败 (环境变量不全? 先 source tools/local/env.sh)"

say "启动 Core (http://localhost:$CORE_PORT, 首次需要下载 Maven 依赖)"
export JDBC_URL="jdbc:postgresql://127.0.0.1:$PG_PORT/$ASKDATA_DB?user=askdata&password=askdata&currentSchema=askdata,public"
export PORT="$CORE_PORT" HTTP_HOST=127.0.0.1 NREPL_PORT="$APP_NREPL_PORT" AI_PLANE_URL="http://127.0.0.1:$AI_PORT"
nohup clojure -M:dev \
  -e "(go)" \
  -e "(require '[hongchuang.askdata.seed :as seed])" \
  -e "(seed/seed-demo! (:db.sql/query-fn integrant.repl.state/system) \"$MODEL\" (:askdata/secrets integrant.repl.state/system))" \
  -e '(println "ASKDATA-READY")' \
  -e '@(promise)' > "$RUN/core.log" 2>&1 &
echo $! > "$RUN/core.pid"
cd "$ROOT"
i=0
until grep -q "ASKDATA-READY" "$RUN/core.log" 2>/dev/null; do
  if ! pid_alive "$RUN/core.pid"; then tail -n 40 "$RUN/core.log" >&2; die "Core 启动失败, 完整日志: $RUN/core.log"; fi
  [ $i -lt 1200 ] || { tail -n 40 "$RUN/core.log" >&2; die "Core 在 20 分钟内没有就绪, 完整日志: $RUN/core.log"; }
  sleep 3; i=$((i + 3))
done
wait_http "http://127.0.0.1:$CORE_PORT/api/health" 60 "Core" "$RUN/core.log" "$RUN/core.pid"
# 数据源清单与连接都在 demo/semantic_model.json 里声明, seed 按编码幂等 upsert, 这里不再改库
ok "Core 已启动, Demo 语义模型与账号已就绪"

# 异构数据源登记: eam/wms/trace/lims/lims_ddl/srm, 按 code 幂等; 缺失才建, 建完逐个测试连接并首扫。
if [ "$USE_DOCKER" = 1 ] && [ "${SKIP_ZZ:-0}" != 1 ]; then
  say "登记异构数据源并首次扫描 (eam/wms/trace/lims/lims_ddl/srm)"
  "$VENV/bin/python" tools/local/seed_sources.py --base "http://127.0.0.1:$CORE_PORT" \
    || die "数据源登记/连接测试失败, 见上方输出与 $RUN/seed-sources.json"
  ok "异构数据源已登记"
fi

# ---------------------------------------------------------------- 完成
LLM=$(printf '%s' "$AI_HEALTH" | "$PYTHON" -c 'import json,sys; d=json.load(sys.stdin); print(d.get("llm") or "")' 2>/dev/null || true)
EMB=$(printf '%s' "$AI_HEALTH" | "$PYTHON" -c 'import json,sys; d=json.load(sys.stdin); print(d.get("embedding") or "")' 2>/dev/null || true)
if [ "$USE_DOCKER" = 1 ] && [ "${SKIP_ZZ:-0}" != 1 ]; then
  ZZ_NOTE=" · eam wms lims lims_ddl srm (验收靶实例)"
else
  ZZ_NOTE=""
fi
cat <<EOF

  红创智能问数已在本机运行:  http://localhost:$CORE_PORT

  账号 (密码均为 demo123):
    admin     管理员          lisi      数据建模师 (语义模型、数据源、知识库)
    zhangwei  华东销售代表     qa_wang   质量经理

  大模型:   ${LLM:-未配置 (规则规划; 设置 DEEPSEEK_API_KEY 后重新运行 up.sh 即可启用)}
  向量模型: ${EMB:-未启用 (只用关键词检索)}
  数据源:   erp mes qms kg (Demo)${ZZ_NOTE:-}
  知识库 Demo 资料: $ROOT/demo/kb/ (在 “数据接入 → 知识库” 上传)

  自检:  tools/local/verify.sh          (smoke; --full 跑全量验收)
  日志:  $RUN/core.log  $RUN/ai.log
  停止:  tools/local/down.sh        (数据保留; --purge 连数据库一起删除)
  REPL:  nREPL 127.0.0.1:$APP_NREPL_PORT (Core 进程内)

EOF
if [ "${NO_OPEN:-0}" != 1 ] && [ "$(uname)" = Darwin ]; then open "http://localhost:$CORE_PORT"; fi
