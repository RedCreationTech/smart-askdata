#!/bin/bash
# 双击运行: 只读检查本机运行环境 (不安装、不修改任何东西), 结果显示在 “终端” 窗口里
cd "$(dirname "$0")/../.." || exit 1
row() { printf '%-14s %s\n' "$1" "$2"; }
ver() { command -v "$1" >/dev/null 2>&1 && { printf '%s  ' "$(command -v "$1")"; "$@" 2>&1 | grep -v "JAVA_TOOL_OPTIONS" | head -1; } || echo "-"; }
echo "== 运行环境 ($(sw_vers -productVersion 2>/dev/null) $(uname -m))"
row java      "$(ver java -version)"
row clojure   "$(ver clojure --version)"
row node      "$(ver node --version)"
row python3   "$(ver python3 --version)"
row docker    "$(ver docker --version)"
row "docker 引擎" "$(docker info --format '{{.ServerVersion}} {{.OperatingSystem}}' 2>/dev/null || echo 未运行)"
row colima    "$(ver colima version)"
row brew      "$(ver brew --version)"
row psql      "$(ver psql --version)"
row pg_ctl    "$(ver pg_ctl --version)"
row mysql     "$(ver mysql --version)"
row mariadb   "$(ver mariadb --version)"
if command -v brew >/dev/null 2>&1; then
  echo "== Homebrew 里相关的软件"
  brew list --formula 2>/dev/null | grep -iE '^(postgres|pgvector|mysql|mariadb|colima|docker|lima|podman|openjdk|clojure|node|python)' | tr '\n' ' '; echo
  brew list --cask 2>/dev/null | grep -iE 'docker|orbstack|rancher|podman|postgres' | tr '\n' ' '; echo
  brew services list 2>/dev/null | grep -iE 'postgres|mysql|mariadb|colima' || true
fi
echo "== 端口 (占用则显示进程)"
for p in 3000 8100 7001 5432 3306 55432 53306; do
  who=$(lsof -nP -iTCP:$p -sTCP:LISTEN 2>/dev/null | awk 'NR==2 {print $1" (pid "$2")"}')
  row "$p" "${who:-空闲}"
done
echo "== 磁盘"; df -h "$HOME" | tail -1
echo; echo "检查完毕, 这个窗口可以关闭。"
