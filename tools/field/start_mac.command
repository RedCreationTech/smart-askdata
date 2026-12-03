#!/bin/bash
# 复用本工作树已准备好的 Mac 评测数据库和生产包。
set -euo pipefail
cd "$(dirname "$0")/../.."
root="$PWD"
state="$root/tools/local/.run/sprint-mac"
mkdir -p "$state"
docker start askdata-local-pg-1 zhizhi-field-pg-1 zhizhi-field-graph-neo-1 >/dev/null
export ASKDATA_BENCH_TIMINGS=1 ASKDATA_EMBED=off
export ASKDATA_META_DSN='host=127.0.0.1 port=55432 dbname=askdata_sprint_mac user=askdata password=askdata'
export JDBC_URL='jdbc:postgresql://127.0.0.1:55432/askdata_sprint_mac?user=askdata&password=askdata&currentSchema=askdata,public'
export HTTP_HOST=127.0.0.1 PORT=3111 NREPL_PORT=7411
export ASKDATA_CORE_URL=http://127.0.0.1:3111 AI_PLANE_URL=http://127.0.0.1:8111
wait_for() {
  for attempt in $(seq 1 90); do
    if curl --max-time 2 -fsS "$1" >/dev/null 2>&1; then return; fi
    sleep 1
  done
  echo "服务未就绪，详见 $2" >&2
  return 1
}
if ! curl -fsS --max-time 2 "$AI_PLANE_URL/internal/v1/health" >/dev/null 2>&1; then
  (cd services/ai; nohup .venv/bin/python -m uvicorn askdata.app:app --host 127.0.0.1 --port 8111 >"$state/ai.log" 2>&1 </dev/null &)
  wait_for "$AI_PLANE_URL/internal/v1/health" "$state/ai.log"
fi
if ! curl -fsS --max-time 2 "$ASKDATA_CORE_URL/api/health" >/dev/null 2>&1; then
  nohup java -Xmx768m -jar apps/core/target/askdata-standalone.jar >"$state/core.log" 2>&1 </dev/null &
  wait_for "$ASKDATA_CORE_URL/api/health" "$state/core.log"
fi
echo "智治引擎已就绪 $ASKDATA_CORE_URL   账号 admin / demo123"
