#!/bin/bash
# 把应用部署 / 升级到服务器 (在开发机上运行, 需要能 ssh 到服务器)。
#   tools/deploy/push.sh <ssh 主机> [部署目录]        例: tools/deploy/push.sh gpu /mnt/smart-data
# 先构建 Core:  (cd apps/core && clojure -T:build all)   → apps/core/target/askdata-standalone.jar
# 上传: 部署脚本 (tools/deploy/server/)、AI Plane 源码、Demo 数据与 jar; 然后在服务器上运行 bin/install.sh。
# 服务器上的 .env、config/、data/ (密钥、账号、数据库) 不会被覆盖。
set -euo pipefail
HOST=${1:?用法: tools/deploy/push.sh <ssh 主机> [部署目录]}
DEST=${2:-/mnt/smart-data}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
JAR=${JAR:-$ROOT/apps/core/target/askdata-standalone.jar}
RSYNC=${RSYNC:-rsync}
say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m ✗ \033[0m %s\n' "$*" >&2; exit 1; }

[ -f "$JAR" ] || die "没有 $JAR, 先构建: (cd apps/core && clojure -T:build all)"
[ -f "$ROOT/demo/out/erp_data.sql" ] || (cd "$ROOT" && python3 demo/generate.py)

say "上传到 $HOST:$DEST"
ssh "$HOST" "mkdir -p '$DEST'/{app,ai/src,demo}"
# 权限统一为 755/644: 数据库容器以 postgres / mysql 用户读取初始化脚本与 Demo 数据
R=("$RSYNC" -rlptz --chmod=D755,F644 --exclude __pycache__)
# 部署脚本: 只更新脚本本身, 不删除服务器上的其他文件 (.env、config/、data/ 不在源里, 不受影响)
"${R[@]}" "$ROOT/tools/deploy/server/" "$HOST:$DEST/"
"${R[@]}" --delete --exclude .venv --exclude .pytest_cache --exclude tests "$ROOT/services/ai/" "$HOST:$DEST/ai/src/"
"${R[@]}" --delete "$ROOT/demo/" "$HOST:$DEST/demo/"
"${R[@]}" --partial "$JAR" "$HOST:$DEST/app/askdata-standalone.jar"
ssh "$HOST" "chmod 755 '$DEST'/bin/*.sh '$DEST'/bin/*.py '$DEST'/init/*/*.sh"

if [ "${NO_INSTALL:-0}" = 1 ]; then echo "已上传 (NO_INSTALL=1, 没有运行 install.sh)"; exit 0; fi
say "在服务器上安装 / 升级"
ssh "$HOST" "bash '$DEST/bin/install.sh'"
