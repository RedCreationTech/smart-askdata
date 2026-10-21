#!/usr/bin/env bash
# 停止本机运行的红创智能问数 (tools/local/up.sh 启动的):
#   tools/local/down.sh            停止 Core、AI Plane 与数据库容器 (数据保留, 下次 up.sh 直接用)
#   tools/local/down.sh --keep-db  只停 Core 与 AI Plane, 数据库容器继续运行
#   tools/local/down.sh --purge    停止并删除数据库容器与数据卷 (下次 up.sh 重新导入 Demo 数据)
set -euo pipefail
. "$(dirname "$0")/env.sh"
cd "$ROOT"

stop_pid "$RUN/core.pid" "Core"
stop_pid "$RUN/ai.pid" "AI Plane"

case "${1:-}" in
  --keep-db) ok "数据库保持运行" ;;
  --purge)
    if [ "$USE_DOCKER" = 1 ]; then compose down -v; ok "已删除数据库容器与数据"; fi ;;
  *)
    if [ "$USE_DOCKER" = 1 ]; then compose stop >/dev/null; ok "已停止数据库容器 (数据保留)"; fi ;;
esac
