"""独立对照 PostgreSQL/MySQL 声明外键和表、列注释；推断关系不冒充声明外键。"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path

import psycopg2
import pymysql
from local.seed_sources import client

TABLES = {"erp": ["region", "sales_order", "sales_order_line"],
          "mes": ["production_line", "production_batch", "qc_inspection"]}


def baseline(source, schema, table):
    password = os.environ.get("ASKDATA_RO_PASSWORD", "askdata_ro")
    if source == "erp":
        conn = psycopg2.connect(host="127.0.0.1", port=int(os.environ.get("PG_PORT", "55432")),
                                dbname="demo_erp", user="askdata_ro", password=password, connect_timeout=5)
    else:
        conn = pymysql.connect(host="127.0.0.1", port=int(os.environ.get("MYSQL_PORT", "53306")),
                               database="demo_mes", user="askdata_ro", password=password, connect_timeout=5)
    try:
        with conn.cursor() as cur:
            if source == "erp":
                cur.execute("SELECT obj_description(c.oid,'pg_class') FROM pg_class c "
                            "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s AND c.relname=%s",
                            (schema, table))
                table_comment = cur.fetchone()[0]
                cur.execute("SELECT a.attname,col_description(c.oid,a.attnum) FROM pg_class c "
                            "JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_attribute a ON a.attrelid=c.oid "
                            "WHERE n.nspname=%s AND c.relname=%s AND a.attnum>0 AND NOT a.attisdropped ORDER BY a.attnum",
                            (schema, table))
                columns = dict(cur.fetchall())
                cur.execute("SELECT a.attname,rn.nspname,rc.relname,ra.attname FROM pg_constraint k "
                            "JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace "
                            "JOIN pg_class rc ON rc.oid=k.confrelid JOIN pg_namespace rn ON rn.oid=rc.relnamespace "
                            "JOIN LATERAL unnest(k.conkey,k.confkey) AS p(src,dst) ON true "
                            "JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=p.src "
                            "JOIN pg_attribute ra ON ra.attrelid=rc.oid AND ra.attnum=p.dst "
                            "WHERE k.contype='f' AND n.nspname=%s AND c.relname=%s", (schema, table))
            else:
                cur.execute("SELECT TABLE_COMMENT FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s",
                            (schema, table))
                table_comment = cur.fetchone()[0] or None
                cur.execute("SELECT COLUMN_NAME,NULLIF(COLUMN_COMMENT,'') FROM information_schema.COLUMNS "
                            "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s ORDER BY ORDINAL_POSITION", (schema, table))
                columns = dict(cur.fetchall())
                cur.execute("SELECT COLUMN_NAME,REFERENCED_TABLE_SCHEMA,REFERENCED_TABLE_NAME,REFERENCED_COLUMN_NAME "
                            "FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s "
                            "AND REFERENCED_TABLE_NAME IS NOT NULL", (schema, table))
            foreign_keys = {col: f"{ref_schema}.{ref_table}.{ref_col}"
                            for col, ref_schema, ref_table, ref_col in cur.fetchall()}
            return {"comment": table_comment, "columns": columns, "foreign_keys": foreign_keys}
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:3000")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    call = client(args.base, "admin", "demo123")
    status, body = call("GET", "/datasources")
    if status != 200:
        raise RuntimeError("无法读取数据源")
    sources = {item["code"]: item for item in body["items"]}
    expected = {"erp": ("postgresql", 55432, "demo_erp"), "mes": ("mysql", 53306, "demo_mes")}
    checks = []
    for code, names in TABLES.items():
        source = sources[code]
        conn = source.get("conn") or {}
        typ, default_port, dbname = expected[code]
        port = int(os.environ.get("PG_PORT" if code == "erp" else "MYSQL_PORT", default_port))
        if (source["type"], conn.get("host"), conn.get("port"), conn.get("database")) != (
                typ, "127.0.0.1", port, dbname):
            raise RuntimeError(f"{code} 平台连接和独立基准不一致")
        status, body = call("GET", f"/datasources/{source['id']}/tables")
        if status != 200:
            raise RuntimeError(f"{code} 表清单不可用")
        tables = {row["table_name"]: row for row in body["items"]}
        for name in names:
            table = tables[name]
            status, detail = call("GET", f"/tables/{table['id']}")
            if status != 200:
                raise RuntimeError(f"{code}/{name} 详情不可用")
            expected_values = baseline(code, table["schema_name"], name)
            columns = detail["columns"]
            actual = {"comment": detail.get("comment"),
                      "columns": {c["column_name"]: c.get("comment") for c in columns},
                      "foreign_keys": {c["column_name"]: c["fk_ref"] for c in columns
                                       if c.get("fk_ref") and (c.get("profile") or {}).get("fk_source") == "declared"}}
            ok = actual == expected_values
            checks.append({"source": code, "table": name, "ok": ok, "expected": expected_values, "actual": actual})
            print(f"{'PASS' if ok else 'FAIL'} {code}/{name}", flush=True)
    evidence = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "scope": "对照数据库系统目录的表注释、列注释与声明外键，不把命名推断关系算作声明外键",
                "checks": checks, "passed": sum(c["ok"] for c in checks), "total": len(checks)}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{evidence['passed']}/{evidence['total']}；证据：{out}")
    return 0 if evidence["passed"] == evidence["total"] == 6 else 1


if __name__ == "__main__":
    raise SystemExit(main())
