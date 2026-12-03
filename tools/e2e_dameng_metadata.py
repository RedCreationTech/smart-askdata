"""通过独立只读 JDBC 对照达梦业务表的实际列目录。"""
import argparse
import base64
from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

from local.seed_sources import client, specs

ROOT = Path(__file__).resolve().parent.parent
TABLES = {"test_item", "test_method", "instrument", "sample_receive", "lab_task",
          "lab_result", "reagent_lot", "oos_record", "coc_release", "tester_cert"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:3000")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    call = client(args.base, "admin", "demo123")
    status, body = call("GET", "/datasources")
    items = body.get("items", body) if isinstance(body, dict) else body
    source = next((d for d in items if d["code"] == "lims"), None)
    configured = specs()["lims"]
    if status != 200 or not source or source["type"] != "dameng":
        raise RuntimeError("达梦数据源不存在")
    if any((source.get("conn") or {}).get(k) != configured["conn"][k] for k in ("host", "port", "database")):
        raise RuntimeError("平台连接地址与独立基准不一致")
    if os.environ.get("ZZ_DM_HOST", "127.0.0.1") != configured["conn"]["host"]:
        raise RuntimeError("JDBC 主机与平台连接地址不一致")
    # Java 子进程继承同一组 ZZ_DM_* 环境变量，避免通过命令行暴露口令。
    jar = ROOT / "apps/core/lib/jdbc/DmJdbcDriver17.jar"
    output = subprocess.run(["java", "--class-path", str(jar), str(ROOT / "tools/DamengMetadata.java")],
                            check=True, capture_output=True, text=True, timeout=60).stdout
    expected = defaultdict(list)
    for line in output.splitlines():
        table, column, typ, pk, nullable = line.split("\t")
        decode = lambda x: base64.b64decode(x).decode("utf-8")
        expected[decode(table)].append((decode(column), decode(typ).lower(), pk == "1", nullable == "1"))
    status, _ = call("POST", f"/datasources/{source['id']}/introspect?wait=true")
    if status != 200:
        raise RuntimeError(f"元数据扫描失败 HTTP {status}")
    status, body = call("GET", f"/datasources/{source['id']}/tables")
    if status != 200:
        raise RuntimeError(f"读取平台表清单失败 HTTP {status}")
    tables = sorted((t for t in body["items"] if t["schema_name"] == "SYSDBA" and t["table_name"] in TABLES),
                    key=lambda t: t["table_name"])
    if {t["table_name"] for t in tables} != TABLES:
        raise RuntimeError("平台未识别完整的 10 张指定业务表")
    checks = []
    for table in tables:
        status, detail = call("GET", f"/tables/{table['id']}")
        actual = [(c["column_name"], c["data_type"].lower(), bool(c["is_pk"]), bool(c["nullable"]))
                  for c in detail.get("columns", [])] if status == 200 else []
        baseline = expected[table["table_name"]]
        checks.append({"table": table["table_name"], "ok": bool(baseline) and baseline == actual,
                       "expected": baseline, "actual": actual, "status": status})
        print(f"{'PASS' if checks[-1]['ok'] else 'FAIL'} {table['table_name']}", flush=True)
    evidence = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source": "lims",
                "method": "独立只读 JDBC 查询达梦系统目录", "tables": checks,
                "passed": sum(c["ok"] for c in checks), "total": len(checks)}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{evidence['passed']}/{evidence['total']}；证据：{out}")
    return 0 if evidence["passed"] == 10 else 1


if __name__ == "__main__":
    sys.exit(main())
