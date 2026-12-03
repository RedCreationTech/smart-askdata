"""指标4 的 4-B2 验收：Neo4j 图数据与关系表在同一逻辑视图下联合查询。
同时覆盖 4-A1 (≥3 异构源)、4-A2 (5 个手写用例 + 1 个向导用例逐行核对)、4-A3 (统一接口)、
4-A4 (跨源向导生成的 SQL) 与 4-B1 (视图持久化后, 源库写入新数据立刻反映, 删掉又回到基线)。

演示数据同源: demo/generate_sources.py 一次生成 eam(PostgreSQL)、wms(MySQL)、trace(Neo4j 图谱),
图谱的 batch_no / equip_code / supplier_code / material_code 与关系表沿用同一批主数据,
所以这里的跨源 JOIN 有真实可核对的业务键, 不是凑出来的样例。
每个用例都用驱动直连各源, 单独算出基准结果, 再与平台统一接口返回的行逐一比对。

前置：Core(:3110) 与 AI Plane(:8110) 已启动；zz-test 靶实例在跑 (demo/generate_sources.py 已灌数)。
运行：python3 tools/e2e_federation_graph.py --base http://127.0.0.1:3110
输出：docs/acceptance/evidence/closure/federation-graph.json
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import decimal
import json
import os
from pathlib import Path
import subprocess
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

NEO4J_PW = os.environ.get("NEO4J_ZZ_PASSWORD", "zztest1234")
ZZ_PW = os.environ.get("ZZ_PASSWORD", "zztest1234")

SOURCES = {
    "trace": {"name": "质量追溯图谱 (同源演示实例)", "type": "neo4j",
              "conn": {"host": "127.0.0.1", "port": 17687, "user": "neo4j"}, "password": NEO4J_PW},
    "eam": {"name": "设备与能源台账 (PostgreSQL)", "type": "postgresql",
            "conn": {"host": "127.0.0.1", "port": 15432, "database": "zz", "user": "zz"}, "password": ZZ_PW},
    "wms": {"name": "仓储物流 (MySQL)", "type": "mysql",
            "conn": {"host": "127.0.0.1", "port": 13306, "database": "zz", "user": "root"}, "password": ZZ_PW},
}

VIEW_CODE = "trace_graph_quality"


# ------------------------------------------------------------------ 平台客户端
def client(base, username="admin", password="demo123"):
    jar = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def call(method, path, body=None):
        req = urllib.request.Request(
            base + "/api/v1" + path,
            method=method,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers={"Content-Type": "application/json"},
        )
        try:
            with opener.open(req) as response:
                raw = response.read().decode("utf-8")
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            raw = error.read().decode("utf-8")
            return error.code, json.loads(raw) if raw else None

    status, result = call("POST", "/auth/login", {"username": username, "password": password})
    assert status == 200, result
    return call


def check(ok, name, detail, steps):
    steps.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'} {name}: {json.dumps(detail, ensure_ascii=False)[:400]}")
    assert ok, (name, detail)


# ------------------------------------------------------------------ 各源基准 (驱动直连)
def neo4j_rows(uri, password, cypher):
    from neo4j import GraphDatabase
    driver = GraphDatabase.driver(uri, auth=("neo4j", password))
    try:
        with driver.session() as session:
            return [dict(record) for record in session.run(cypher)]
    finally:
        driver.close()


def pg_rows(sql, args=None):
    import psycopg2
    with psycopg2.connect(host="127.0.0.1", port=15432, dbname="zz", user="zz", password=ZZ_PW) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall()


def pg_exec(sql, args=None):
    """4-B1 实测用: 在演示靶库临时写一行再删回原状 (只碰 alarm_event 的探针主键)。"""
    import psycopg2
    with psycopg2.connect(host="127.0.0.1", port=15432, dbname="zz", user="zz", password=ZZ_PW) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.rowcount


def mysql_rows(sql):
    import pymysql
    conn = pymysql.connect(host="127.0.0.1", port=13306, user="root", password=ZZ_PW, database="zz")
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()
    finally:
        conn.close()


def dameng_baseline_rows():
    """只读 JDBC 直连，不经平台代理或联邦查询，失败时禁止回退到平台结果。"""
    root = Path(__file__).resolve().parent.parent
    jar = root / "apps/core/lib/jdbc/DmJdbcDriver17.jar"
    source = root / "tools/DamengBaseline.java"
    result = subprocess.run(["java", "-cp", str(jar), str(source)], capture_output=True,
                            text=True, timeout=120, check=False)
    if result.returncode:
        raise RuntimeError(f"达梦独立 JDBC 基准失败 (退出码 {result.returncode})")
    return [tuple(base64.b64decode(part, validate=True).decode("utf-8")
                  for part in line.split("\t")) for line in result.stdout.splitlines() if line]


def num(v):
    if v is None or v == "":
        return None
    if isinstance(v, (decimal.Decimal, int, float)):
        return round(float(v), 4)
    return round(float(str(v)), 4)


def cell(v):
    """平台返回的单元格 → 可与驱动结果直接对比的值 (数值统一保留 4 位)。"""
    if isinstance(v, decimal.Decimal):
        return num(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return str(v)
    return v


def rows_of(result):
    return [[cell(v) for v in r] for r in (result.get("rows") or [])]


# ------------------------------------------------------------------ 数据源登记与扫描
def ensure_datasources(call):
    _, listed = call("GET", "/datasources")
    have = {d["code"]: d for d in listed.get("items", [])}
    ids = {}
    for code, spec in SOURCES.items():
        if code in have:
            ids[code] = have[code]["id"]
            continue
        status, created = call("POST", "/datasources", {"code": code, **spec})
        assert status == 201, (code, status, created)
        ids[code] = created["id"]
    for code, ds_id in ids.items():
        status, t = call("POST", f"/datasources/{ds_id}/test")
        assert status == 200 and t.get("ok"), (code, status, t)
    return ids


def ensure_scans(call, ids):
    _, listed = call("GET", "/datasources")
    for code, ds_id in ids.items():
        row = next(d for d in listed["items"] if d["id"] == ds_id)
        # 图投影的命名/字段会随连接器升级；图源每轮必须重扫，不能拿旧快照冒充当前实现。
        if code == "trace" or not row.get("table_count"):
            status, scan = call("POST", f"/datasources/{ds_id}/introspect?wait=true")
            assert status == 200 and scan.get("status") == "succeeded", (code, status, scan)
    _, listed = call("GET", "/datasources")
    return {d["code"]: d.get("table_count") for d in listed["items"] if d["code"] in ids}


# ------------------------------------------------------------------ 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:3110")
    ap.add_argument("--neo4j-uri", default="bolt://127.0.0.1:17687")
    ap.add_argument("--out", default="docs/acceptance/evidence/closure/federation-graph.json")
    args = ap.parse_args()

    call = client(args.base)
    steps = []
    ids = ensure_datasources(call)
    check(True, "datasource.registered", {"ids": ids, "types": {c: SOURCES[c]["type"] for c in SOURCES}}, steps)

    counts = ensure_scans(call, ids)
    check(all(counts.get(c) for c in SOURCES), "scan.table_counts", counts, steps)

    _, catalog = call("GET", "/federation/catalog")
    trace = next((s for s in catalog["sources"] if s["code"] == "trace"), None)
    graph_tables = {t["table"]: t for t in (trace or {}).get("tables", [])}
    node_labels = sorted(t["table"] for t in graph_tables.values() if t.get("table_type") == "node_label")
    rel_types = sorted(t["table"] for t in graph_tables.values() if t.get("table_type") == "relationship")
    check(node_labels and rel_types, "catalog.graph_entities",
          {"node_labels": node_labels, "relationship_types": rel_types}, steps)

    batch_cols = [c["name"] for c in graph_tables["Batch"]["columns"]]
    edge_cols = [c["name"] for c in graph_tables["edge_PRODUCED_OF"]["columns"]]
    check(batch_cols[:2] == ["node_id", "labels"] and "batch_no" in batch_cols
          and edge_cols[:5] == ["rel_id", "start_id", "end_id", "start_label", "end_label"],
          "catalog.projection_columns", {"Batch": batch_cols, "edge_PRODUCED_OF": edge_cols}, steps)

    def preview(sql, sources, limit=1000, params=None):
        status, out = call("POST", "/federation/preview",
                           {"sql": " ".join(sql.split()), "sources": sources, "limit": limit,
                            "params": params or {}})
        assert status == 200, (status, out)
        return out

    # 用例 1 · JOIN: 图谱设备节点 × PostgreSQL 维保工单
    sql1 = """
SELECT e.equip_code, e.equip_name, m.order_no, m.downtime_hours
FROM trace.graph.Equipment e
JOIN eam.public.maint_order m ON m.equip_code = e.equip_code
ORDER BY e.equip_code, m.order_no"""
    graph_eq = {r["e.equip_code"]: r["e.equip_name"]
                for r in neo4j_rows(args.neo4j_uri, NEO4J_PW,
                                    "MATCH (e:Equipment) RETURN e.equip_code, e.equip_name")}
    orders = pg_rows("SELECT equip_code, order_no, downtime_hours FROM maint_order ORDER BY equip_code, order_no")
    expect1 = [[c, graph_eq[c], o, num(d)] for c, o, d in orders if c in graph_eq]
    out1 = preview(sql1, ["trace", "eam"])
    got1 = [[r[0], r[1], r[2], num(r[3])] for r in rows_of(out1)]
    check(got1 == expect1 and len(expect1) > 100, "join.graph_x_postgres",
          {"rows": len(got1), "sample": got1[:3], "expected_rows": len(expect1),
           "modes": {s["code"]: s["mode"] for s in out1["sources"]}}, steps)

    # 用例 2 · 聚合: 图谱供货关系 (Supplier→Material) × MySQL 入库明细
    sql2 = """
SELECT s.supplier_code, s.supplier_name, count(*) AS line_cnt, sum(l.qty) AS total_qty
FROM trace.graph.edge_SUPPLIES sp
JOIN trace.graph.Supplier s ON s.node_id = sp.start_id
JOIN trace.graph.Material mt ON mt.node_id = sp.end_id
JOIN wms.zz.inbound_line l ON l.material_code = mt.material_code
GROUP BY 1, 2 ORDER BY 1"""
    supplies = neo4j_rows(args.neo4j_uri, NEO4J_PW,
                          "MATCH (s:Supplier)-[:SUPPLIES]->(m:Material) RETURN s.supplier_code, s.supplier_name, m.material_code")
    per_material = {mat: (cnt, qty) for mat, cnt, qty in
                    mysql_rows("SELECT material_code, count(*), sum(qty) FROM inbound_line GROUP BY material_code")}
    agg = {}
    for row in supplies:
        cnt, qty = per_material.get(row["m.material_code"], (0, decimal.Decimal(0)))
        cur = agg.setdefault(row["s.supplier_code"], [row["s.supplier_name"], 0, decimal.Decimal(0)])
        cur[1] += cnt
        cur[2] += qty
    expect2 = [[k, v[0], v[1], num(v[2])] for k, v in sorted(agg.items()) if v[1]]
    out2 = preview(sql2, ["trace", "wms"])
    got2 = [[r[0], r[1], r[2], num(r[3])] for r in rows_of(out2)]
    check(got2 == expect2, "aggregate.graph_x_mysql",
          {"suppliers": len(got2), "top": got2[:3], "expected": expect2[:3]}, steps)

    # 用例 3 · UNION: 图谱投影与关系台账的设备清单并排
    sql3 = """
SELECT 'graph' AS src, e.equip_code AS code FROM trace.graph.Equipment e
UNION ALL
SELECT 'ledger' AS src, m.equip_code AS code FROM eam.public.equipment m
ORDER BY src, code"""
    ledger = [r[0] for r in pg_rows("SELECT equip_code FROM equipment ORDER BY equip_code")]
    expect3 = [["graph", c] for c in sorted(graph_eq)] + [["ledger", c] for c in ledger]
    out3 = preview(sql3, ["trace", "eam"])
    got3 = rows_of(out3)
    check(got3 == expect3 and sorted(graph_eq) == sorted(ledger), "union.graph_and_ledger",
          {"rows": len(got3), "graph_only": sorted(set(graph_eq) - set(ledger)),
           "ledger_only": sorted(set(ledger) - set(graph_eq))}, steps)

    # 用例 4 · 三源子查询: 图谱偏差链路 × PG 报警计数 × MySQL 领料计数
    sql4 = """
SELECT d.deviation_id, d.level, b.batch_no, al.alarms, ob.out_lines, ob.out_qty
FROM trace.graph.edge_OCCURRED_ON r
JOIN trace.graph.Deviation d ON d.node_id = r.start_id
JOIN trace.graph.Batch b ON b.node_id = r.end_id
JOIN (SELECT batch_no, count(*) AS alarms FROM eam.public.alarm_event GROUP BY batch_no) al ON al.batch_no = b.batch_no
JOIN (SELECT batch_no, count(*) AS out_lines, sum(qty) AS out_qty FROM wms.zz.outbound_line GROUP BY batch_no) ob ON ob.batch_no = b.batch_no
ORDER BY b.batch_no, d.deviation_id"""
    dev_batch = neo4j_rows(args.neo4j_uri, NEO4J_PW,
                           "MATCH (dv:Deviation)-[:OCCURRED_ON]->(b:Batch) RETURN dv.deviation_id, dv.level, b.batch_no ORDER BY b.batch_no")
    alarm_cnt = {bn: c for bn, c in pg_rows("SELECT batch_no, count(*) FROM alarm_event GROUP BY batch_no")}
    out_agg = {bn: (c, q) for bn, c, q in
               mysql_rows("SELECT batch_no, count(*), sum(qty) FROM outbound_line WHERE batch_no IS NOT NULL GROUP BY batch_no")}
    expect4 = [[d["dv.deviation_id"], d["dv.level"], d["b.batch_no"], alarm_cnt[d["b.batch_no"]],
                out_agg[d["b.batch_no"]][0], num(out_agg[d["b.batch_no"]][1])]
               for d in dev_batch
               if d["b.batch_no"] in alarm_cnt and d["b.batch_no"] in out_agg]
    expect4.sort(key=lambda r: (r[2], r[0]))
    out4 = preview(sql4, ["trace", "eam", "wms"])
    got4 = [[r[0], r[1], r[2], r[3], r[4], num(r[5])] for r in rows_of(out4)]
    check(got4 == expect4, "join.three_sources_with_subquery",
          {"rows": len(got4), "rows_detail": got4[:3], "expected": expect4[:3],
           "sources": [{k: v for k, v in s.items() if k in ("code", "mode", "type")} for s in out4["sources"]]},
          steps)

    # 用例 5 · LEFT JOIN + 聚合: 图谱批次×产品 × PG 报警
    sql5 = """
SELECT p.product_name, count(DISTINCT b.batch_no) AS batches, count(a.alarm_id) AS alarms
FROM trace.graph.edge_PRODUCED_OF q
JOIN trace.graph.Product p ON p.node_id = q.end_id
JOIN trace.graph.Batch b ON b.node_id = q.start_id
LEFT JOIN eam.public.alarm_event a ON a.batch_no = b.batch_no
GROUP BY 1 ORDER BY 1"""
    prod_batch = {}
    for r in neo4j_rows(args.neo4j_uri, NEO4J_PW,
                        "MATCH (b:Batch)-[:PRODUCED_OF]->(p:Product) RETURN p.product_name, b.batch_no"):
        prod_batch.setdefault(r["p.product_name"], set()).add(r["b.batch_no"])
    batch_alarm = dict(pg_rows("SELECT batch_no, count(*) FROM alarm_event GROUP BY batch_no"))
    expect5 = [[name, len(batches), sum(batch_alarm.get(b, 0) for b in batches)]
               for name, batches in sorted(prod_batch.items())]
    out5 = preview(sql5, ["trace", "eam"])
    got5 = rows_of(out5)
    check(got5 == expect5, "aggregate.graph_left_join_postgres",
          {"products": len(got5), "top": sorted(got5, key=lambda r: -r[2])[:3]}, steps)

    # 取数方式与截断口径披露
    src_map = {s["code"]: s for s in out4["sources"]}
    graph_tables_out = src_map["trace"]["tables"]
    check(src_map["trace"]["mode"] == "materialize" and src_map["eam"]["mode"] == "attach"
          and src_map["wms"]["mode"] == "attach"
          and all(t.get("kind") in ("node_label", "relationship") for t in graph_tables_out),
          "mode.graph_materialize_relational_attach",
          {"trace": {"mode": src_map["trace"]["mode"], "tables": graph_tables_out},
           "eam": src_map["eam"]["mode"], "wms": src_map["wms"]["mode"]}, steps)

    # 失败路径: 图谱里没有的标签
    status, err = call("POST", "/federation/preview",
                       {"sql": "SELECT * FROM trace.graph.NoSuchLabel LIMIT 1", "sources": ["trace"], "limit": 1})
    check(status == 422 and err["error"]["code"] == "federation.table_missing",
          "error.graph_entity_missing", {"status": status, "error": err["error"]}, steps)

    # 4-A4 跨源向导: 图谱实体 + 关系表 → 低代码生成跨源 SQL
    wizard = {
        "mode": "join",
        "entities": [
            {"source": "trace", "schema": "graph", "table": "Batch",
             "columns": [{"name": "batch_no"}]},
            {"source": "eam", "schema": "public", "table": "alarm_event",
             "columns": [{"name": "batch_no"}, {"name": "alarm_id", "agg": "count"}, {"name": "alarm_level"}]},
        ],
        "joins": [{"type": "inner", "left": {"entity": 0, "column": "batch_no"},
                   "right": {"entity": 1, "column": "batch_no"}}],
        "filters": [{"entity": 1, "column": "alarm_level", "op": ">=", "value": "3"}],
        "aggregates": True,
    }
    status, gen = call("POST", "/federation/generate", wizard)
    check(status == 200 and gen.get("sql") and "trace" in (gen.get("sources") or []),
          "wizard.graph_entity_sql",
          {"status": status, "sql": gen.get("sql"), "params": gen.get("params"),
           "sources": gen.get("sources")}, steps)
    out6 = preview(gen["sql"], ["trace", "eam"], params=gen.get("params"))
    alarm_high = {bn: c for bn, c in
                 pg_rows("SELECT batch_no, count(*) FROM alarm_event WHERE alarm_level >= 3 GROUP BY batch_no")}
    graph_batches = {r["b.batch_no"] for r in
                     neo4j_rows(args.neo4j_uri, NEO4J_PW, "MATCH (b:Batch) RETURN b.batch_no")}
    expect6 = sorted([[bn, alarm_high[bn]] for bn in alarm_high if bn in graph_batches])
    cols6 = [c["name"] for c in out6["columns"]]
    cnt_idx = next((i for i, n in enumerate(cols6) if n == "alarm_id" or n.startswith("count")), 0)
    got6 = sorted([[r[0], int(r[cnt_idx])] for r in rows_of(out6)])
    check(got6 == expect6 and len(got6) > 5, "wizard.graph_x_postgres_rows",
          {"columns": cols6, "rows": len(got6), "count_column_index": cnt_idx,
           "first": got6[:3], "baseline_first": expect6[:3]}, steps)

    # 4-A3 统一接口: 存为逻辑视图后经单一查询端点执行
    _, views = call("GET", "/federation/views")
    existing = next((v for v in views.get("items", []) if v.get("code") == VIEW_CODE), None)
    if existing:
        view_id = existing["id"]
    else:
        status, created = call("POST", "/federation/views",
                               {"code": VIEW_CODE, "name": "图谱批次 × 设备报警 质量追溯联合视图",
                                "description": "指标4 的 4-B2: Neo4j 图谱投影与关系台账在同一逻辑视图下联合查询",
                                "sql": " ".join(sql4.split()), "sources": ["trace", "eam", "wms"],
                                "max_rows": 1000, "timeout_ms": 60000, "status": "active"})
        check(status == 201, "view.created", {"status": status, "body": created}, steps)
        view_id = created["id"]
    status, view = call("GET", f"/federation/views/{view_id}")
    status, qr = call("POST", f"/federation/views/{view_id}/query", {"limit": 1000})
    got_q = [[r[0], r[1], r[2], r[3], r[4], num(r[5])] for r in rows_of(qr)]
    check(status == 200 and got_q == expect4 and view.get("status") == "active",
          "view.query_through_single_endpoint",
          {"view_id": view_id, "sources": view.get("sources"), "rows": len(got_q),
           "first": got_q[:2], "elapsed_ms": qr.get("elapsed_ms")}, steps)

    # 4-B1 持久化 + 数据源变更后重查即反映最新数据: 往 eam 插一行同批次报警 → 视图计数 +1 → 删掉后回到原值
    probe_id = 900001
    probe_row = got_q[0]
    probe_batch = probe_row[2]
    alarms_before = pg_rows("SELECT count(*) FROM alarm_event WHERE batch_no = %s", (probe_batch,))[0][0]
    template = pg_rows("SELECT equip_code, alarm_level, alarm_text, occurred_at, ack_by "
                       "FROM alarm_event WHERE batch_no = %s ORDER BY alarm_id LIMIT 1", (probe_batch,))[0]
    pg_exec("INSERT INTO alarm_event (alarm_id, equip_code, alarm_level, alarm_text, occurred_at, batch_no, ack_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (probe_id, template[0], template[1], "验收探针", template[3], probe_batch, template[4]))
    try:
        _, qr2 = call("POST", f"/federation/views/{view_id}/query", {"limit": 1000})
        got_after = [[r[0], r[1], r[2], r[3], r[4], num(r[5])] for r in rows_of(qr2)]
        after_row = next((r for r in got_after if r[0] == probe_row[0]), None)
        check(after_row is not None and after_row[3] == alarms_before + 1,
              "freshness.view_reflects_new_rows",
              {"batch_no": probe_batch, "alarms_before": alarms_before,
               "alarms_after_insert": after_row[3] if after_row else None,
               "probe_alarm_id": probe_id}, steps)
    finally:
        deleted = pg_exec("DELETE FROM alarm_event WHERE alarm_id = %s", (probe_id,))
        _, qr3 = call("POST", f"/federation/views/{view_id}/query", {"limit": 1000})
        got_restored = [[r[0], r[1], r[2], r[3], r[4], num(r[5])] for r in rows_of(qr3)]
        check(deleted == 1 and got_restored == got_q,
              "freshness.probe_removed_and_view_back_to_baseline",
              {"deleted_rows": deleted, "rows_after_delete": len(got_restored),
               "identical_to_baseline": got_restored == got_q}, steps)

    # 4-A1 的三方言组合: 达梦 LIMS × PostgreSQL 设备台账 × MySQL 仓储 (需求建议的 "MySQL + PostgreSQL + 达梦")
    _, cat_now = call("GET", "/federation/catalog")
    lims = next((s for s in cat_now["sources"] if s.get("code") == "lims"), None)
    if not (lims or {}).get("tables"):
        call("POST", "/admin/grants/datasource", {"role": "admin", "datasource": "lims", "granted": True})
        _, cat_now = call("GET", "/federation/catalog")
        lims = next((s for s in cat_now["sources"] if s.get("code") == "lims"), None)
    check(bool((lims or {}).get("tables")), "catalog.dameng_available",
          {"lims_tables": ["%s.%s" % (t["schema"], t["table"]) for t in (lims or {}).get("tables", [])]}, steps)

    dm_oos = dameng_baseline_rows()
    alarm_cnt = {bn: c for bn, c in pg_rows("SELECT batch_no, count(*) FROM alarm_event GROUP BY batch_no")}
    out_cnt = {bn: c for bn, c in
               mysql_rows("SELECT batch_no, count(*) FROM outbound_line WHERE batch_no IS NOT NULL GROUP BY batch_no")}
    expect7 = sorted([[bn, oos, int(alarm_cnt[bn]), int(out_cnt[bn])]
                      for bn, oos in dm_oos if bn in alarm_cnt and bn in out_cnt])
    sql7 = """
SELECT o.batch_no, o.oos_no, al.alarms, ob.out_lines
FROM lims.SYSDBA.oos_record o
JOIN (SELECT batch_no, count(*) AS alarms FROM eam.public.alarm_event GROUP BY batch_no) al ON al.batch_no = o.batch_no
JOIN (SELECT batch_no, count(*) AS out_lines FROM wms.zz.outbound_line GROUP BY batch_no) ob ON ob.batch_no = o.batch_no
ORDER BY o.batch_no, o.oos_no"""
    out7 = preview(sql7, ["lims", "eam", "wms"])
    got7 = sorted([[r[0], r[1], int(r[2]), int(r[3])] for r in rows_of(out7)])
    check(got7 == expect7 and len(got7) > 20, "join.dameng_pg_mysql_three_dialects",
          {"rows": len(got7), "sample": got7[:3],
           "modes": {s["code"]: s["mode"] for s in out7["sources"]},
           "truncated": out7.get("truncated"), "elapsed_ms": out7.get("elapsed_ms"),
           "baseline_method": "达梦使用独立 JVM JDBC 只读直连；PG/MySQL 使用 psycopg2/pymysql 直连，"
                              "三源结果在脚本中独立计算 JOIN"}, steps)

    evidence = {
        "indicator": "指标4 4-B2 Neo4j 图数据与关系表同视图联合查询",
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "base": args.base,
        "demo_data_origin": "demo/generate_sources.py (eam=PostgreSQL, wms=MySQL, trace=Neo4j, 同一批主数据与业务键)",
        "datasource_ids": ids,
        "scanned_tables": counts,
        "graph_projection": {"node_labels": node_labels, "relationship_types": rel_types,
                             "batch_columns": batch_cols, "edge_columns": edge_cols},
        "cases": [
            {"name": "JOIN 图谱设备×PG维保", "sql": " ".join(sql1.split()), "rows": len(got1)},
            {"name": "聚合 图谱供货关系×MySQL入库", "sql": " ".join(sql2.split()), "rows": len(got2)},
            {"name": "UNION 图谱投影×PG台账", "sql": " ".join(sql3.split()), "rows": len(got3)},
            {"name": "三源子查询 图谱偏差×PG报警×MySQL领料", "sql": " ".join(sql4.split()), "rows": len(got4)},
            {"name": "LEFT JOIN 聚合 图谱批次产品×PG报警", "sql": " ".join(sql5.split()), "rows": len(got5)},
            {"name": "跨源向导生成的图×表视图", "sql": gen["sql"], "rows": len(got6)},
            {"name": "三方言 JOIN 达梦OOS×PG报警×MySQL领料", "sql": " ".join(sql7.split()), "rows": len(got7)},
        ],
        "view": {"id": view_id, "code": VIEW_CODE, "sources": view.get("sources")},
        "checks": steps,
    }
    path = os.path.join(os.path.abspath(os.getcwd()), args.out) if not os.path.isabs(args.out) else args.out
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # 真浏览器走查的证据由人工/另一个脚本产生并写进同一份 JSON, 重跑本脚本时保留下来
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            prior = json.load(f)
        known = {c["name"] for c in steps}
        steps.extend(c for c in prior.get("checks", [])
                     if str(c.get("name", "")).startswith("browser.") and c.get("name") not in known)
        if prior.get("browser_walkthrough"):
            evidence["browser_walkthrough"] = prior["browser_walkthrough"]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(evidence, f, ensure_ascii=False, indent=2, default=str)
    print(f"\n证据包已写入 {path} ({len(steps)} 项检查)")


if __name__ == "__main__":
    main()
