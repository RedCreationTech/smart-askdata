"""在独立 PostgreSQL 副本中创建合成表，核验空值与特殊字符的分页预览。"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import uuid

import psycopg2
from psycopg2 import sql
from local.seed_sources import client


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:3110")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    call = client(args.base, "admin", "demo123")
    status, body = call("GET", "/datasources")
    source = next((s for s in body["items"] if s["code"] == "erp"), None) if status == 200 else None
    config = source.get("conn") or {} if source else {}
    if (config.get("host"), config.get("port"), config.get("database")) != ("127.0.0.1", 56432, "demo_erp"):
        raise RuntimeError("拒绝在非独立验收库中创建样本表")
    name = "zz_preview_chars_" + uuid.uuid4().hex[:8]
    rows = [(1, "中文"), (2, None), (3, "引号 ' \"，换行\n第二行"), (4, "特殊字符 %_\\🙂")]
    conn = psycopg2.connect(host="127.0.0.1", port=56432, dbname="demo_erp", user="postgres",
                            password=os.environ.get("PERF_PG_PASSWORD", "askdata-perf-local"), connect_timeout=5)
    try:
        with conn, conn.cursor() as cur:
            cur.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, note text)").format(sql.Identifier(name)))
            cur.executemany(sql.SQL("INSERT INTO {} VALUES (%s, %s)").format(sql.Identifier(name)), rows)
            cur.execute(sql.SQL("GRANT SELECT ON {} TO askdata_ro").format(sql.Identifier(name)))
            cur.execute(sql.SQL("SELECT id, note FROM {} ORDER BY id").format(sql.Identifier(name)))
            baseline = [list(row) for row in cur.fetchall()]
    finally:
        conn.close()
    status, _ = call("POST", f"/datasources/{source['id']}/introspect?wait=true")
    if status != 200:
        raise RuntimeError(f"采集样本表失败 HTTP {status}")
    status, body = call("GET", f"/datasources/{source['id']}/tables")
    table = next((t for t in body["items"] if t["table_name"] == name), None) if status == 200 else None
    if not table:
        raise RuntimeError("平台未采集到样本表")
    pages = []
    for offset in (0, 2):
        st, page = call("GET", f"/tables/{table['id']}/sample?limit=2&offset={offset}")
        pages.append({"status": st, "result": page})
    actual = [row for p in pages if p["status"] == 200 for row in p["result"].get("rows", [])]
    ok = (all(p["status"] == 200 for p in pages) and actual == baseline
          and pages[0]["result"].get("has_more") is True and pages[1]["result"].get("has_more") is False)
    evidence = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "table": name,
                "scope": "独立演示库中的合成数据：中文、NULL、引号、换行、反斜线、百分号和 emoji",
                "baseline": baseline, "pages": pages, "ok": ok}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{'PASS' if ok else 'FAIL'} 特殊字符分页；证据：{out}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
