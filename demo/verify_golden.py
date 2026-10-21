#!/usr/bin/env python3
"""
执行 acceptance.yaml 中全部黄金 SQL, 检查可执行、结果非空, 并打印参考结果。
用于: (1) 修改 generate.py 或演示库结构后的回归; (2) 评测器的期望结果来源。

    pip install pyyaml psycopg2-binary pymysql
    ERP_DSN="host=localhost dbname=demo_erp user=postgres" \
    MES_DSN="mysql://root@localhost/demo_mes" \
    python3 demo/verify_golden.py [--json expected.json]
"""
import argparse
import datetime as dt
import decimal
import json
import os
import sys
from urllib.parse import urlparse

import yaml


def pg_conn():
    import psycopg2
    return psycopg2.connect(os.environ.get("ERP_DSN", "dbname=demo_erp"))


def my_conn():
    import pymysql
    u = urlparse(os.environ.get("MES_DSN", "mysql://root@localhost/demo_mes"))
    return pymysql.connect(host=u.hostname or "localhost", port=u.port or 3306, user=u.username or "root",
                           password=u.password or "", database=u.path.lstrip("/"), charset="utf8mb4")


def norm(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    return v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "acceptance.yaml"))
    ap.add_argument("--json", help="把结果写成 JSON (评测期望值)")
    args = ap.parse_args()

    spec = yaml.safe_load(open(args.file, encoding="utf-8"))
    conns = {"erp": pg_conn(), "mes": my_conn()}
    out, failed = {}, 0
    for case in spec["cases"] + spec.get("guards", []):
        g = case.get("golden")
        if not g:
            print(f"{case['code']:4} {case['expect']['intent']:13} (无黄金 SQL)")
            continue
        cur = conns[g["datasource"]].cursor()
        try:
            cur.execute(g["sql"])
            cols = [d[0] for d in cur.description]
            rows = [[norm(v) for v in r] for r in cur.fetchall()]
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"{case['code']:4} FAIL  {e}")
            conns[g["datasource"]].rollback()
            continue
        ok = len(rows) > 0 and any(v is not None for v in rows[0])
        failed += 0 if ok else 1
        out[case["code"]] = {"columns": cols, "rows": rows}
        preview = rows[0] if len(rows) == 1 else f"{len(rows)} 行, 首行 {rows[0] if rows else None}"
        print(f"{case['code']:4} {'OK  ' if ok else 'EMPTY'} {g['datasource']}  {cols}  {preview}")
    if args.json:
        json.dump(out, open(args.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
