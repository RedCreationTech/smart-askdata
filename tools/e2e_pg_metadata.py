"""PostgreSQL/金仓：从 information_schema 独立核对 10 张业务表。"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys

import psycopg2
from local.seed_sources import client, specs

BUSINESS_TABLES = {
    "eam": {"equip_category", "equipment", "line_equip_bind", "maint_plan", "maint_order",
            "maint_order_item", "spare_part", "stock_ledger", "calib_record", "energy_meter"},
    "srm": {"supplier", "supplier_qualify", "material_supplier", "purchase_order",
            "purchase_order_line", "price_agreement", "audit_record", "delivery_eval",
            "supplier_contact", "supplier_bank"},
}


def norm_type(value):
    value = re.sub(r"\s+", " ", value.lower().strip())
    return value.replace("character varying", "varchar").replace("decimal", "numeric")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=("eam", "srm"), required=True)
    parser.add_argument("--base", default="http://127.0.0.1:3000")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    configured = specs()[args.source]
    call = client(args.base, "admin", "demo123")
    status, body = call("GET", "/datasources")
    items = body.get("items", body) if isinstance(body, dict) else body
    source = next((d for d in items if d["code"] == args.source), None)
    if status != 200 or not source or source["type"] != configured["type"]:
        raise RuntimeError("平台数据源不存在或类型不一致")
    config, expected_config = source.get("conn") or {}, configured["conn"]
    if any(config.get(k) != expected_config.get(k) for k in ("host", "port", "database")):
        raise RuntimeError("平台连接地址与独立基准不一致")
    status, _ = call("POST", f"/datasources/{source['id']}/introspect?wait=true")
    if status != 200:
        raise RuntimeError(f"元数据扫描失败 HTTP {status}")
    status, body = call("GET", f"/datasources/{source['id']}/tables")
    schema = "public" if args.source == "eam" else "PUBLIC"
    tables = sorted((t for t in body["items"] if t["schema_name"] == schema
                     and t["table_name"] in BUSINESS_TABLES[args.source]),
                    key=lambda t: t["table_name"])
    if {t["table_name"] for t in tables} != BUSINESS_TABLES[args.source]:
        raise RuntimeError("平台未识别完整的 10 张指定业务表")
    conn = psycopg2.connect(host=config["host"], port=config["port"], dbname=config["database"],
                            user=config["user"], password=configured["password"], connect_timeout=5)
    checks = []
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW server_version")
            version = cur.fetchone()[0]
            for table in tables:
                cur.execute("SELECT column_name,data_type,character_maximum_length,numeric_precision,"
                            "numeric_scale,is_nullable FROM information_schema.columns "
                            "WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position",
                            (schema, table["table_name"]))
                raw_columns = cur.fetchall()
                cur.execute("SELECT k.column_name FROM information_schema.table_constraints t "
                            "JOIN information_schema.key_column_usage k ON k.constraint_name=t.constraint_name "
                            "AND k.table_schema=t.table_schema AND k.table_name=t.table_name "
                            "WHERE t.table_schema=%s AND t.table_name=%s AND t.constraint_type='PRIMARY KEY'",
                            (schema, table["table_name"]))
                keys = {r[0] for r in cur.fetchall()}
                expected = []
                for name, typ, length, precision, scale, nullable in raw_columns:
                    if typ.lower() == "character varying" and length is not None:
                        typ = f"varchar({length})"
                    elif typ.lower() in ("numeric", "decimal") and precision is not None:
                        typ = f"numeric({precision},{scale or 0})"
                    expected.append((name, norm_type(typ), name in keys, nullable.upper() == "YES"))
                status, detail = call("GET", f"/tables/{table['id']}")
                actual = [(c["column_name"], norm_type(c["data_type"]), bool(c["is_pk"]), bool(c["nullable"]))
                          for c in detail.get("columns", [])] if status == 200 else []
                ok = bool(expected) and expected == actual
                checks.append({"table": table["table_name"], "ok": ok, "expected": expected,
                               "actual": actual, "status": status})
                print(f"{'PASS' if ok else 'FAIL'} {args.source}/{table['table_name']}", flush=True)
    finally:
        conn.close()
    evidence = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source": args.source,
                "type": source["type"], "version": version, "schema": schema, "tables": checks,
                "passed": sum(c["ok"] for c in checks), "total": len(checks)}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{evidence['passed']}/{evidence['total']}；证据：{out}")
    return 0 if evidence["passed"] == 10 else 1


if __name__ == "__main__":
    sys.exit(main())
