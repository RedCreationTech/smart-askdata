#!/usr/bin/env bash
# 一键自检: 对已经用 up.sh 启动的本机实例跑验收检查, 输出结论与 JSON 报告。
#
#   tools/local/verify.sh                 # smoke (约 1 分钟): 服务健康 + 数据源连通 + 确定性解析
#   tools/local/verify.sh --full          # 加: AI 单元/契约测试、跨源联合查询、图挖掘、五方言建表实跑
#   tools/local/verify.sh --llm           # 加: 大模型依赖项 (37 样本解析准确率 + 15 条自然语言建表)
#   tools/local/verify.sh --full --llm    # 全部检查
#   tools/local/verify.sh --full --llm --fail-on-skip  # 步骤或 pytest 测试有跳过即返回非零
#
# 前置: tools/local/up.sh 已成功执行 (Core/AI Plane 在跑); 靶实例相关项在 zz-test 未启动时自动跳过。
# 退出码: 0 = 全部通过 (允许跳过); 1 = 有失败项。JSON 报告: tools/local/.run/verify.json
set -uo pipefail
. "$(dirname "$0")/env.sh"
cd "$ROOT"

BASE="http://127.0.0.1:$CORE_PORT"
AI="http://127.0.0.1:$AI_PORT"
FULL=0 LLM=0 DDL_LIVE=0 FAIL_ON_SKIP=0
for arg in ${1+"$@"}; do
  case "$arg" in
    --full) FULL=1 DDL_LIVE=1 ;;
    --llm) LLM=1 ;;
    --no-ddl-live) DDL_LIVE=0 ;;
    --fail-on-skip) FAIL_ON_SKIP=1 ;;
    -h|--help) sed -n '1,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "未知参数: $arg (可用: --full --llm --no-ddl-live --fail-on-skip)" ;;
  esac
done
LEVEL="smoke"; [ "$FULL" = 1 ] && LEVEL="full"; [ "$LLM" = 1 ] && LEVEL="${LEVEL}+llm"

PY_BIN="$VENV/bin/python"
[ -x "$PY_BIN" ] || PY_BIN="$PYTHON"

mkdir -p "$RUN"
RES="$RUN/verify-results.tsv"
: > "$RES"
FAILS=0 SKIPS=0
STEP=0

record() {   # record <PASS|FAIL|SKIP> <名称> <明细>
  printf '%s\t%s\t%s\n' "$1" "$2" "$(printf '%s' "${3:-}" | tr '\t\n' '  ')" >> "$RES"
  case "$1" in
    PASS) ok "$2" ;;
    SKIP) SKIPS=$((SKIPS + 1)); warn "$2 (跳过${3:+: $3})" ;;
    *)    FAILS=$((FAILS + 1)); printf '\033[1;31m ✗ \033[0m %s%s\n' "$2" "${3:+ — $3}" >&2 ;;
  esac
}

run_step() {  # run_step <名称> <命令...>; 明细取日志末尾一行
  local name=$1; shift
  STEP=$((STEP + 1))
  local log="$RUN/verify-$STEP.log" rc=0
  say "$name"
  "$@" > "$log" 2>&1 || rc=$?
  if [ "$rc" = 0 ] && [ "$FAIL_ON_SKIP" = 1 ] && printf '%s' "$name" | grep -q '单元与契约测试' \
      && grep -Eq '(^|[,[:space:]])[1-9][0-9]* skipped' "$log"; then
    record FAIL "$name" "pytest 存在跳过项; 日志 $log"
  elif [ "$rc" = 0 ]; then
    record PASS "$name" "$(tail -n 1 "$log" | cut -c1-160)"
  else
    record FAIL "$name" "退出码 $rc; 日志 $log"
    tail -n 15 "$log" >&2
  fi
}

http_ok() {   # http_ok <url>
  [ "$(curl -s -o /dev/null -m 10 -w '%{http_code}' "$1" 2>/dev/null || true)" = 200 ]
}

zz_up() {
  for p in "$ZZ_PG_PORT" "$ZZ_MYSQL_PORT" "$ZZ_NEO4J_PORT" "$ZZ_KES_PORT" "$ZZ_DM_PORT"; do
    port_busy "$p" || return 1
  done
  return 0
}

# ================================================================ smoke
say "自检级别: $LEVEL (Core $BASE / AI Plane $AI)"

if http_ok "$BASE/api/health"; then
  record PASS "Core 健康检查 /api/health" "$(curl -s "$BASE/api/health" | cut -c1-120)"
else
  record FAIL "Core 健康检查 /api/health" "未就绪, 先运行 tools/local/up.sh 并查看 $RUN/core.log"
fi

AI_HEALTH=""
if http_ok "$AI/internal/v1/health"; then
  AI_HEALTH=$(curl -s "http://127.0.0.1:$AI_PORT/internal/v1/health")
  record PASS "AI Plane 健康检查 /internal/v1/health" "$(printf '%s' "$AI_HEALTH" | cut -c1-140)"
else
  record FAIL "AI Plane 健康检查 /internal/v1/health" "未就绪, 查看 $RUN/ai.log"
fi

if zz_up; then
  run_step "确认演示库和验收靶库均为真实 MySQL" "$PY_BIN" tools/local/check_mysql.py
  run_step "异构数据源连通 (eam/wms/lims/lims_ddl/srm/trace)" \
    "$PY_BIN" tools/local/seed_sources.py --check --no-scan --base "$BASE" \
      --out "$RUN/verify-datasources.json"
else
  record SKIP "异构数据源连通" "zz-test 靶实例未启动 (up.sh 时用 SKIP_ZZ=1)"
fi

run_step "指标2 加分项: YAML/XML 确定性解析 (不依赖大模型)" \
  "$PY_BIN" tools/e2e_parse_formats.py --base "$BASE" \
    --out "$RUN/verify-parse-formats.json"

# ================================================================ --full
if [ "$FULL" = 1 ]; then
  run_step "AI Plane 单元与契约测试" \
    bash -c "cd '$ROOT/services/ai' && '$PY_BIN' -m pytest tests -q -p no:cacheprovider"

  if port_busy "$NEO4J_PORT"; then
    run_step "图挖掘: 采样口径/两跳/最短路径/全路径/回写" \
      "$PY_BIN" tools/e2e_graphmine_flow.py --base "$BASE" \
        --neo4j-uri "bolt://127.0.0.1:$NEO4J_PORT" --neo4j-password "$NEO4J_PASSWORD" \
        --out "$RUN/verify-graphmine.json"
  else
    record SKIP "图挖掘" "Neo4j(:$NEO4J_PORT) 未启动"
  fi

  if zz_up; then
    run_step "MySQL 10 张表的字段、类型、主键和可空性与数据库独立对照" \
      "$PY_BIN" tools/e2e_mysql_metadata.py --base "$BASE" --port "$ZZ_MYSQL_PORT" --database "$ZZ_DB" \
        --out "$RUN/verify-mysql-metadata.json"
    run_step "跨源联合查询: Neo4j 图谱 + 关系表同视图 (4-A/4-B)" \
      env NEO4J_ZZ_PASSWORD="$ZZ_PASSWORD" \
      "$PY_BIN" tools/e2e_federation_graph.py --base "$BASE" \
        --neo4j-uri "bolt://127.0.0.1:$ZZ_NEO4J_PORT" \
        --out "$RUN/verify-federation.json"

    # 建表实跑用全量配置 (含达梦, 走 Core 的 JVM JDBC 代理); 连接/采集/预览排除达梦:
    # 该测试会在收尾时 DROP 临时表, 而代理通道按安全白名单只允许 CREATE/INDEX/COMMENT。
    ZZ_JSON=$("$PY_BIN" - <<'EOF'
import json, os
pw = os.environ.get("ZZ_PASSWORD", "zztest1234")
host = "127.0.0.1"
ds = {
    "zz_pg": {"type": "postgresql", "host": host, "port": int(os.environ["ZZ_PG_PORT"]), "database": "zz", "user": "zz", "password": pw},
    "zz_mysql": {"type": "mysql", "host": host, "port": int(os.environ["ZZ_MYSQL_PORT"]), "database": "zz", "user": "root", "password": pw},
    "zz_kes": {"type": "kingbase", "host": host, "port": int(os.environ["ZZ_KES_PORT"]), "database": "zz", "user": "SYSTEM", "password": os.environ.get("ZZ_KES_PASSWORD", pw)},
    "zz_dm": {"type": "dameng", "host": host, "port": int(os.environ["ZZ_DM_PORT"]), "database": "", "user": "SYSDBA", "password": pw},
    "zz_neo4j": {"type": "neo4j", "uri": f"bolt://{host}:{os.environ['ZZ_NEO4J_PORT']}", "user": "neo4j", "password": pw},
}
print(json.dumps(ds, ensure_ascii=False))
EOF
)
    ZZ_JSON_SQL=$("$PY_BIN" -c 'import json,os,sys; d=json.loads(sys.argv[1]); d.pop("zz_dm"); print(json.dumps(d, ensure_ascii=False))' "$ZZ_JSON")

    run_step "指标1 真实数据库: 连接测试/元数据采集/数据预览" \
      env ASKDATA_CORE_URL="$BASE" AI_PLANE_TOKEN="${AI_PLANE_TOKEN:-dev-ai-plane-token}" \
          ASKDATA_DATASOURCES="$ZZ_JSON_SQL" \
          ASKDATA_NEO4J_URI="bolt://127.0.0.1:$ZZ_NEO4J_PORT" ASKDATA_NEO4J_PASSWORD="$ZZ_PASSWORD" \
      bash -c "cd '$ROOT/services/ai' && '$PY_BIN' -m pytest tests/test_connectors_live.py -q -p no:cacheprovider"

    if [ "$DDL_LIVE" = 1 ]; then
      run_step "指标3 五方言建表实跑 (建表 → 执行 → 元数据回读)" \
        env ASKDATA_DDL_LIVE=1 ASKDATA_CORE_URL="$BASE" AI_PLANE_TOKEN="${AI_PLANE_TOKEN:-dev-ai-plane-token}" \
            ASKDATA_DATASOURCES="$ZZ_JSON" \
        bash -c "cd '$ROOT/services/ai' && '$PY_BIN' -m pytest tests/test_ddl_live.py -q -p no:cacheprovider"
    fi
  else
    record SKIP "跨源联合查询" "zz-test 靶实例未启动"
    record SKIP "指标1 真实数据库" "zz-test 靶实例未启动"
    record SKIP "指标3 五方言建表实跑" "zz-test 靶实例未启动"
  fi
fi

# ================================================================ --llm
if [ "$LLM" = 1 ]; then
  case "$AI_HEALTH" in
    *'"llm":null'*|*'"llm": null'*|'')
      record FAIL "大模型已配置" "AI Plane 未加载大模型, 用 DEEPSEEK_API_KEY=... tools/local/up.sh 重启" ;;
    *)
      run_step "指标2 大模型解析: 37 样本逐单元格比对" \
        env ASKDATA_AI_URL="$AI" AI_PLANE_TOKEN="${AI_PLANE_TOKEN:-dev-ai-plane-token}" \
        "$PY_BIN" demo/verify_parse.py --out "$RUN/verify-parse-accuracy.json"
      run_step "指标3 大模型建表: 15 条自然语言 → 五方言 DDL" \
        "$PY_BIN" tools/e2e_ddl_nl.py --base "$BASE" ;;
  esac
fi

# ================================================================ 汇总
"$PY_BIN" - "$RES" "$RUN/verify.json" "$LEVEL" "$BASE" "$AI" "$FULL" "$LLM" <<'EOF'
import datetime, json, sys
res, out, level, base, ai, full, llm = sys.argv[1:8]
rows = []
with open(res, encoding="utf-8") as fh:
    for line in fh:
        status, name, detail = (line.rstrip("\n").split("\t") + ["", ""])[:3]
        if status:
            rows.append({"status": status, "name": name, "detail": detail})
summary = {
    "level": level,
    "time": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
    "core": base,
    "ai_plane": ai,
    "full": full == "1",
    "llm": llm == "1",
    "passed": sum(r["status"] == "PASS" for r in rows),
    "failed": sum(r["status"] == "FAIL" for r in rows),
    "skipped": sum(r["status"] == "SKIP" for r in rows),
    "checks": rows,
}
with open(out, "w", encoding="utf-8") as fh:
    json.dump(summary, fh, ensure_ascii=False, indent=2)
print(f"\n  通过 {summary['passed']} · 失败 {summary['failed']} · 跳过 {summary['skipped']}")
print(f"  报告: {out}")
EOF

if [ "$FAILS" != 0 ] || { [ "$FAIL_ON_SKIP" = 1 ] && [ "$SKIPS" != 0 ]; }; then
  die "自检有 $FAILS 项失败、$SKIPS 项跳过, 详见 $RUN/verify.json 与 $RUN/verify-*.log"
fi
if [ "$SKIPS" != 0 ]; then
  warn "所执行的自检通过，但有 $SKIPS 项跳过 ($LEVEL)"
else
  ok "所执行的自检通过 ($LEVEL)"
fi
warn "自检仅覆盖列出的检查，不等同全部需求验收；自然语言 DDL 生成检查和逐条真实执行须分别统计。"
