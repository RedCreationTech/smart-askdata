"""五库各三张业务表的预览分页，与独立驱动读取的数据对照。"""
import argparse
import base64
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import subprocess

import psycopg2
import pymysql
from neo4j import GraphDatabase
from askdata.connectors.base import json_value
from local.seed_sources import client, specs

ROOT = Path(__file__).resolve().parent.parent
TABLES = {"eam": ["energy_meter", "equipment", "maint_plan"],
          "wms": ["material_lot", "storage_area", "warehouse"],
          "lims": ["instrument", "lab_task", "test_item"],
          "srm": ["purchase_order", "supplier", "supplier_contact"],
          "trace": ["Batch", "Deviation", "Equipment"]}


def sql_baseline(source, schema, table, pk):
    cfg = specs()[source]
    conn = cfg["conn"]
    if source == "wms":
        db = pymysql.connect(**conn, password=cfg["password"], connect_timeout=5)
        quote = lambda s: "`" + s.replace("`", "``") + "`"
    else:
        db = psycopg2.connect(host=conn["host"], port=conn["port"], dbname=conn["database"],
                              user=conn["user"], password=cfg["password"], connect_timeout=5)
        quote = lambda s: '"' + s.replace('"', '""') + '"'
    try:
        with db.cursor() as cur:
            cur.execute(f"SELECT * FROM {quote(schema)}.{quote(table)} ORDER BY "
                        + ", ".join(map(quote, pk)) + " LIMIT 4")
            return [d[0] for d in cur.description], [[json_value(v) for v in row] for row in cur.fetchall()]
    finally:
        db.close()


def dm_rows(table, pk):
    if len(pk) != 1:
        raise ValueError("达梦本次基准只支持单列主键")
    jar = ROOT / "apps/core/lib/jdbc/DmJdbcDriver17.jar"
    result = subprocess.run(["java", "--class-path", str(jar), str(ROOT / "tools/DamengSampleBaseline.java"),
                             table, pk[0]], check=True, capture_output=True, text=True, timeout=60)
    lines = [line.split("\t") for line in result.stdout.splitlines()]
    def decode(item):
        return None if item == "N" else base64.b64decode(item[1:]).decode()
    return [decode(item) for item in lines[0][1:]], [[decode(item) for item in line[1:]] for line in lines[1:]]


def dm_equal(actual, expected):
    if actual is None or expected is None:
        return actual is None and expected is None
    if isinstance(actual, (int, float)) and not isinstance(actual, bool):
        try:
            return Decimal(str(actual)) == Decimal(expected)
        except InvalidOperation:
            return False
    if isinstance(actual, str) and "T" in actual:
        try:
            return datetime.fromisoformat(actual) == datetime.fromisoformat(expected)
        except ValueError:
            pass
    return str(actual) == expected


def graph_rows(label):
    cfg = specs()["trace"]
    conn = cfg["conn"]
    with GraphDatabase.driver(f"bolt://{conn['host']}:{conn['port']}", auth=(conn["user"], cfg["password"])) as driver:
        with driver.session() as s:
            return [{"node_id": row["id"], "labels": row["labels"], **dict(row["props"])}
                    for row in s.run(f"MATCH (n:`{label}`) RETURN elementId(n) AS id, labels(n) AS labels, "
                                     "properties(n) AS props ORDER BY elementId(n) LIMIT 4")]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:3110")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    call = client(args.base, "admin", "demo123")
    status, body = call("GET", "/datasources")
    if status != 200:
        raise RuntimeError("数据源列表不可用")
    sources = {s["code"]: s for s in body["items"]}
    checks = []
    for code, names in TABLES.items():
        source = sources[code]
        expected = specs()[code]["conn"]
        if any((source.get("conn") or {}).get(k) != expected.get(k) for k in ("host", "port", "database")):
            raise RuntimeError(f"{code} 的平台连接与直连基准不一致")
        status, body = call("GET", f"/datasources/{source['id']}/tables")
        if status != 200:
            raise RuntimeError(f"{code} 的表清单不可用")
        tables = {t["table_name"]: t for t in body["items"]}
        for name in names:
            table = tables[name]
            status, detail = call("GET", f"/tables/{table['id']}")
            pk = [col["column_name"] for col in detail["columns"] if col["is_pk"]]
            pages = []
            for offset in (0, 2):
                st, data = call("GET", f"/tables/{table['id']}/sample?limit=2&offset={offset}")
                pages.append({"status": st, "result": data})
            ok = all(p["status"] == 200 and p["result"].get("offset") == i * 2
                     and p["result"].get("pageable") for i, p in enumerate(pages))
            if not ok:
                checks.append({"source": code, "table": name, "ok": False, "pages": pages})
                print(f"FAIL {code}/{name}: 预览请求失败", flush=True)
                continue
            flattened = [row for p in pages for row in p["result"]["rows"]]
            cols = pages[0]["result"]["columns"]
            if code == "trace":
                baseline = graph_rows(name)
                actual = [dict(zip(p["result"]["columns"], row)) for p in pages for row in p["result"]["rows"]]
                matches = len(actual) == len(baseline) and all(
                    all(value == baseline[i].get(key) for key, value in row.items()) and
                    all(row.get(key) == value for key, value in baseline[i].items())
                    for i, row in enumerate(actual))
                evidence_baseline = "Neo4j 独立驱动核对节点标识、标签及页面属性"
            elif code == "lims":
                baseline_cols, baseline = dm_rows(name, pk)
                matches = (cols == baseline_cols and len(flattened) == len(baseline) and all(
                    len(row) == len(baseline[i]) and all(dm_equal(value, baseline[i][j])
                                                         for j, value in enumerate(row))
                    for i, row in enumerate(flattened)))
                evidence_baseline = "达梦独立 JDBC 核对所有列与前四行"
            else:
                baseline_cols, baseline = sql_baseline(code, table["schema_name"], name, pk)
                matches = cols == baseline_cols and flattened == baseline
                evidence_baseline = "独立数据库驱动核对所有列与前四行"
            matches = matches and len(flattened) >= 3 and pages[0]["result"]["has_more"]
            checks.append({"source": code, "table": name, "ok": bool(matches), "primary_key": pk,
                           "baseline_scope": evidence_baseline, "pages": pages})
            print(f"{'PASS' if matches else 'FAIL'} {code}/{name}", flush=True)
    evidence = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "checks": checks,
                "passed": sum(c["ok"] for c in checks), "total": len(checks)}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"{evidence['passed']}/{evidence['total']}；证据：{out}")
    return 0 if evidence["passed"] == evidence["total"] == 15 else 1


if __name__ == "__main__":
    raise SystemExit(main())
