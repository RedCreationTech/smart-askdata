#!/bin/bash
# 红创智能问数 运维命令 (在服务器上运行)
#   smartdata.sh status               容器状态与健康检查
#   smartdata.sh logs [服务] [行数]    查看日志 (服务: web core ai pg mariadb; 默认 core)
#   smartdata.sh restart [服务]        重启 (不带服务 = 全部)
#   smartdata.sh stop | start          停止 / 启动全部
#   smartdata.sh set-llm-key          输入 DeepSeek key (不显示、不进历史记录), 写入 config/llm.env 并重启 AI Plane
#   smartdata.sh disable-llm          清空大模型配置, 回到规则模式
#   smartdata.sh accounts             显示账号与密码
#   smartdata.sh backup               备份元数据库到 backups/ (语义模型、用户、问答记录、知识库)
#   smartdata.sh restore <备份文件>    用备份覆盖元数据库 (先自动备份当前数据; 需输入 yes 确认, 或 FORCE=1)
set -euo pipefail
cd "$(dirname "$0")/.."
dc() { docker-compose "$@"; }
set -a; . ./.env; set +a

ai_health() { dc exec -T ai python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8100/internal/v1/health').read().decode())" 2>/dev/null; }
wait_ai() {
  for _ in $(seq 1 60); do h=$(ai_health) && { echo "AI Plane: $h"; return 0; }; sleep 2; done
  dc logs --tail 30 ai; return 1
}

case "${1:-status}" in
  status)
    dc ps
    echo; echo "Core: $(curl -fsS -m 5 "http://127.0.0.1:${WEB_PORT}/api/health" || echo 不可用)"
    echo "AI Plane: $(ai_health || echo 不可用)" ;;
  logs)    dc logs --tail "${3:-200}" -f "${2:-core}" ;;
  restart) shift; dc restart "$@" ;;
  stop)    dc stop ;;
  start)   dc up -d ;;
  set-llm-key)
    read -r -s -p "DeepSeek API key (输入时不显示): " KEY; echo
    [ -n "$KEY" ] || { echo "没有输入, 已取消"; exit 1; }
    ( umask 077
      printf '%s\n' "# 由 smartdata.sh set-llm-key 写入" "ASKDATA_LLM_PROVIDER=openai" \
        "ASKDATA_LLM_BASE_URL=https://api.deepseek.com/v1" "ASKDATA_LLM_MODEL=deepseek-chat" \
        "ASKDATA_LLM_API_KEY=$KEY" > config/llm.env )
    unset KEY
    chmod 600 config/llm.env
    dc up -d --force-recreate ai >/dev/null 2>&1
    wait_ai ;;
  disable-llm)
    ( umask 077; echo "# 为空 = 规则模式; 运行 smartdata.sh set-llm-key 启用 DeepSeek" > config/llm.env )
    dc up -d --force-recreate ai >/dev/null 2>&1
    wait_ai ;;
  accounts) cat config/accounts.txt ;;
  backup)
    mkdir -p backups
    f="backups/askdata-$(date +%Y%m%d-%H%M%S).sql.gz"
    dc exec -T pg pg_dump -U postgres -d askdata | gzip > "$f"
    chmod 600 "$f"; echo "已备份: $(pwd)/$f ($(du -h "$f" | cut -f1))" ;;
  restore)
    f=${2:?用法: smartdata.sh restore backups/askdata-时间.sql.gz}
    [ -f "$f" ] || { echo "没有这个文件: $f"; exit 1; }
    gzip -t "$f" || { echo "备份文件损坏: $f"; exit 1; }
    if [ "${FORCE:-0}" != 1 ]; then
      read -r -p "将用 $f 覆盖当前的元数据库 (语义模型、用户、问答记录、知识库)。确认请输入 yes: " ans
      [ "$ans" = yes ] || { echo "已取消"; exit 1; }
    fi
    "$0" backup                                   # 先留一份当前数据
    dc stop core ai
    dc exec -T pg psql -q -X -U postgres -d postgres -c "DROP DATABASE askdata WITH (FORCE)" -c "CREATE DATABASE askdata OWNER askdata"
    gunzip -c "$f" | dc exec -T pg psql -q -X -v ON_ERROR_STOP=1 -U postgres -d askdata > /dev/null
    dc up -d ai core
    for _ in $(seq 1 90); do curl -fsS -m 3 "http://127.0.0.1:${WEB_PORT}/api/health" >/dev/null 2>&1 && break; sleep 2; done
    echo "已恢复: $f"; "$0" status | tail -2 ;;
  *) sed -n '2,12p' "$0"; exit 1 ;;
esac
