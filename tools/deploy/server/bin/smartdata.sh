#!/bin/bash
# 红创智能问数 运维命令 (在服务器上运行)
#   smartdata.sh status               容器状态与健康检查
#   smartdata.sh logs [服务] [行数]    查看日志 (服务: web core ai pg mysql; 默认 core)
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
pg_admin() { dc exec -T pg psql -q -X -v ON_ERROR_STOP=1 -U postgres -d postgres "$@"; }
start_after_failed_restore() {
  dc up -d ai core >/dev/null 2>&1 || echo "警告: 未能重新启动服务，请查看容器状态。" >&2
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
    umask 077; mkdir -p backups
    tmp=$(mktemp "backups/.askdata-$(date +%Y%m%d-%H%M%S)-XXXXXXXX")
    if ! dc exec -T pg pg_dump -U postgres -d askdata | gzip > "$tmp" || ! gzip -t "$tmp"; then
      rm -f "$tmp"; echo "备份失败，未生成备份文件。" >&2; exit 1
    fi
    f="backups/askdata-${tmp##*/.askdata-}.sql.gz"
    mv "$tmp" "$f"; echo "已备份: $(pwd)/$f ($(du -h "$f" | cut -f1))" ;;
  restore)
    f=${2:?用法: smartdata.sh restore backups/askdata-时间.sql.gz}
    [ -f "$f" ] || { echo "没有这个文件: $f"; exit 1; }
    gzip -t "$f" || { echo "备份文件损坏: $f"; exit 1; }
    if [ "${FORCE:-0}" != 1 ]; then
      read -r -p "将用 $f 覆盖当前的元数据库 (语义模型、用户、问答记录、知识库)。确认请输入 yes: " ans
      [ "$ans" = yes ] || { echo "已取消"; exit 1; }
    fi
    # 先在独立库中执行整个备份并核验核心表；失败时原库和服务保持不变。
    suffix="$(date +%Y%m%d%H%M%S)_$$_${RANDOM}"
    staged="askdata_restore_${suffix}"
    previous="askdata_previous_${suffix}"
    pg_admin -c "CREATE DATABASE ${staged} OWNER askdata"
    if ! gunzip -c "$f" | dc exec -T pg psql -q -X -v ON_ERROR_STOP=1 -U postgres -d "$staged" >/dev/null ||
       [ "$(dc exec -T pg psql -X -v ON_ERROR_STOP=1 -U postgres -d "$staged" -Atqc \
         "SELECT to_regclass('askdata.tenant') IS NOT NULL AND to_regclass('askdata.datasource') IS NOT NULL AND to_regclass('askdata.model_release') IS NOT NULL")" != t ]; then
      pg_admin -c "DROP DATABASE ${staged} WITH (FORCE)" || true
      echo "备份预演失败，原数据库未切换。" >&2; exit 1
    fi
    if ! dc stop core ai; then
      pg_admin -c "DROP DATABASE ${staged} WITH (FORCE)" || true
      start_after_failed_restore; echo "停止服务失败，原数据库未切换。" >&2; exit 1
    fi
    if ! "$0" backup; then
      pg_admin -c "DROP DATABASE ${staged} WITH (FORCE)" || true
      start_after_failed_restore; echo "切换前备份失败，原数据库未切换。" >&2; exit 1
    fi
    if ! pg_admin -c "ALTER DATABASE askdata ALLOW_CONNECTIONS false" \
         -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'askdata' AND pid <> pg_backend_pid()" \
         -c "ALTER DATABASE askdata RENAME TO ${previous}"; then
      pg_admin -c "ALTER DATABASE askdata ALLOW_CONNECTIONS true" || true
      pg_admin -c "DROP DATABASE ${staged} WITH (FORCE)" || true
      start_after_failed_restore; echo "原数据库重命名失败，请检查数据库状态。" >&2; exit 1
    fi
    if ! pg_admin -c "ALTER DATABASE ${staged} RENAME TO askdata"; then
      pg_admin -c "ALTER DATABASE ${previous} RENAME TO askdata" -c "ALTER DATABASE askdata ALLOW_CONNECTIONS true" || \
        echo "自动回退失败；原库保留为 ${previous}，请人工恢复。" >&2
      start_after_failed_restore; exit 1
    fi
    if ! dc up -d ai core; then
      echo "服务启动失败；原库保留为 ${previous}，请检查并按文档回退。" >&2; exit 1
    fi
    healthy=0
    for _ in $(seq 1 "${SMARTDATA_HEALTH_ATTEMPTS:-90}"); do
      if curl -fsS -m 3 "http://127.0.0.1:${WEB_PORT}/api/health" >/dev/null 2>&1; then healthy=1; break; fi
      sleep 2
    done
    if [ "$healthy" != 1 ]; then
      echo "恢复后健康检查失败；原库保留为 ${previous}，请检查并按文档回退。" >&2; exit 1
    fi
    echo "已恢复: ${f}；切换前原库保留为 ${previous}" ;;
  *) sed -n '2,12p' "$0"; exit 1 ;;
esac
