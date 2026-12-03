"""对照 MySQL information_schema 独立核验至少 10 张表的字段、类型、主键和可空性。"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys

import pymysql
from local.seed_sources import client


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:3000")
    parser.add_argument("--datasource", default="wms")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("ZZ_MYSQL_PORT", "13306")))
    parser.add_argument("--database", default=os.environ.get("ZZ_DB", "zz"))
    parser.add_argument("--user", default="root")
    parser.add_argument("--out", default="tools/local/.run/mysql-metadata.json")
    args = parser.parse_args()
    call = client(args.base, "admin", "demo123")
    status, body = call("GET", "/datasources")
    if status != 200:
        raise RuntimeError("无法获取数据源列表")
    items = body.get("items", body) if isinstance(body, dict) else body
    source = next((d for d in items if d["code"] == args.datasource), None)
    if not source or source["type"] != "mysql":
        raise RuntimeError("验收数据源不存在或不是 MySQL")
    config = source.get("conn") or {}
    if (config.get("host"), int(config.get("port", 0)), config.get("database")) != (args.host, args.port, args.database):
        raise RuntimeError("平台数据源地址与独立基准不一致，拒绝比较")
    status, body = call("POST", f"/datasources/{source['id']}/introspect?wait=true")
    if status != 200:
        raise RuntimeError(f"元数据扫描失败 HTTP {status}")
    status, body = call("GET", f"/datasources/{source['id']}/tables")
    if status != 200:
        raise RuntimeError(f"读取平台表清单失败 HTTP {status}")
    tables = sorted((t for t in body["items"] if t["schema_name"] == args.database
                     and not t["table_name"].startswith(("nl_", "zz_"))), key=lambda t: t["table_name"])[:10]
    if len(tables) < 10:
        raise RuntimeError(f"可用的非临时业务表不足 10 张: {len(tables)}")
    conn = pymysql.connect(host=args.host, port=args.port, database=args.database, user=args.user,
                           password=os.environ.get("ZZ_PASSWORD", "zztest1234"), connect_timeout=5)
    checks = []
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT VERSION(), @@version_comment")
            version, comment = cur.fetchone()
            identity = f"{version} {comment}".lower()
            if "mysql" not in identity or "mariadb" in identity:
                raise RuntimeError("基准实例不是 MySQL")
            for table in tables:
                cur.execute("SELECT COLUMN_NAME, COLUMN_TYPE, COLUMN_KEY, IS_NULLABLE "
                            "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s "
                            "ORDER BY ORDINAL_POSITION", (args.database, table["table_name"]))
                expected = [(name, typ.lower(), key == "PRI", null == "YES")
                            for name, typ, key, null in cur.fetchall()]
                status, detail = call("GET", f"/tables/{table['id']}")
                actual = [(c["column_name"], c["data_type"].lower(), bool(c["is_pk"]), bool(c["nullable"]))
                          for c in detail.get("columns", [])] if status == 200 else []
                checks.append({"table": table["table_name"], "ok": bool(expected) and expected == actual,
                               "expected": expected, "actual": actual, "status": status})
                print(f"{'PASS' if checks[-1]['ok'] else 'FAIL'} {table['table_name']}", flush=True)
    finally:
        conn.close()
    evidence = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "source": args.datasource, "database": args.database,
                "version": version, "version_comment": comment, "tables": checks,
                "passed": sum(c["ok"] for c in checks), "total": len(checks)}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{evidence['passed']}/{len(checks)}；证据: {out}")
    return 0 if evidence["passed"] == 10 else 1


if __name__ == "__main__":
    sys.exit(main())
