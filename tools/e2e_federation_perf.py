"""指标4 的 4-C1 查询性能实测：3 源关联查询的延迟分布 (P50/P95/最大)。

口径先说清楚：需求写的是"3 源、每源 ≥1 万行"。业务演示库里只有 `erp` 有万行级表
(订单 14,646 / 订单行 27,111)，`mes`、`qms`、图谱投影都是千行级；所以另外建了一组
可重复的万行级基准表 (`tools/seed_perf_volume.py`)：
  erp.sales_order          14,646 (真实业务表)
  qms.bench_field_feedback 20,000 (order_no/batch_no 取自 erp/mes 真实主键)
  mes.bench_qc_inspection  60,000 (batch_no 取自 mes.production_batch)
本脚本同时跑业务库的三源关联与这组万行级三源关联, 并用驱动直连逐项核对行数与汇总值,
不拿平台自己的输出自证。

前置：Core(:3110) 与 AI Plane(:8110) 已启动；数据源 erp/mes/qms/trace/eam/wms 已注册并扫描。
运行：services/ai/.venv/bin/python tools/e2e_federation_perf.py --base http://127.0.0.1:3110 [--runs 20]
输出：docs/acceptance/evidence/closure/federation-perf.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import decimal
import json
import os
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

RUNS_DEFAULT = 20
VIEW_CODES = ("trace_eam_wms_alarm_out", "trace_graph_quality")
# 视图里的过滤条件在保存时变成了命名参数 ($f0); 性能实测固定用同一组参数值, 保证逐次可比
PARAM_SAMPLES = {"f0": "3"}

# 与 demo/generate_sources.py / demo/generate.py 一致的靶库连接 (口令仅本机演示用)
ZZ_PW = os.environ.get("ZZ_PASSWORD", "zztest1234")
RO_PW = os.environ.get("ASKDATA_RO_PASSWORD", "askdata_ro")
PG_LOCAL = {"host": "127.0.0.1", "port": 55432, "user": "askdata_ro", "password": RO_PW}
MY_LOCAL = {"host": "127.0.0.1", "port": 53306, "user": "askdata_ro", "password": RO_PW,
            "database": "demo_mes", "charset": "utf8mb4"}

# 逐源真实行数 (驱动直连统计, 不用平台返回的估算值)
VOLUME_QUERIES = {
    "erp.sales_order": ("pg", "demo_erp", "select count(*) from sales_order"),
    "erp.sales_order_line": ("pg", "demo_erp", "select count(*) from sales_order_line"),
    "qms.field_feedback": ("pg", "demo_qms", "select count(*) from field_feedback"),
    "mes.qc_inspection": ("my", None, "select count(*) from qc_inspection"),
    "mes.production_batch": ("my", None, "select count(*) from production_batch"),
    "eam.alarm_event": ("zz_pg", None, "select count(*) from alarm_event"),
    "wms.outbound_line": ("zz_my", None, "select count(*) from outbound_line"),
}

# 三源关系表关联: erp 订单×订单行 (万行级) × qms 现场反馈 × mes 检验
BIG_JOIN = """
SELECT count(*) AS matched, sum(f.qty) AS feedback_qty, sum(l.amount_excl_tax) AS amount
FROM erp.public.sales_order s
JOIN erp.public.sales_order_line l ON l.order_id = s.order_id
JOIN qms.public.field_feedback f ON f.order_no = s.order_no
JOIN mes.demo_mes.qc_inspection q ON q.batch_no = f.batch_no
"""

# 4-C1 万行级基准: 3 源每源参与表 ≥1 万行, 关联后 6 万行再聚合
BENCH_VOLUME_QUERIES = {
    "erp.sales_order": ("pg", "demo_erp", "select count(*) from sales_order"),
    "qms.bench_field_feedback": ("pg", "demo_qms", "select count(*) from bench_field_feedback"),
    "mes.bench_qc_inspection": ("my", None, "select count(*) from bench_qc_inspection"),
}

BENCH_JOIN = """
SELECT count(*) AS matched, sum(f.qty) AS feedback_qty,
       sum(CASE WHEN i.is_pass = 0 THEN 1 ELSE 0 END) AS failed_inspections,
       count(DISTINCT f.order_no) AS orders
FROM erp.public.sales_order s
JOIN qms.public.bench_field_feedback f ON f.order_no = s.order_no
JOIN mes.demo_mes.bench_qc_inspection i ON i.batch_no = f.batch_no
"""

# 三源(图+PG+MySQL)已保存逻辑视图, 走统一查询端点
GRAPH_VIEW_SQL = """
SELECT count(*) AS alarms, count(DISTINCT t0.batch_no) AS batches
FROM trace.graph.Batch t0
JOIN eam.public.alarm_event t1 ON t1.batch_no = t0.batch_no
"""


def client(base, username="admin", password="demo123"):
    jar = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def call(method, path, body=None):
        req = urllib.request.Request(
            base + "/api/v1" + path, method=method,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers={"Content-Type": "application/json"})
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


def row_counts():
    import psycopg2
    import pymysql
    out = {}
    for name, (kind, dbname, sql) in {**VOLUME_QUERIES, **BENCH_VOLUME_QUERIES}.items():
        if kind == "pg":
            conn = psycopg2.connect(**{**PG_LOCAL, "dbname": dbname})
        elif kind == "zz_pg":
            conn = psycopg2.connect(host="127.0.0.1", port=15432, dbname="zz", user="zz", password=ZZ_PW)
        elif kind == "my":
            conn = pymysql.connect(**MY_LOCAL)
        else:
            conn = pymysql.connect(host="127.0.0.1", port=13306, user="root", password=ZZ_PW, database="zz")
        with conn, conn.cursor() as cur:
            cur.execute(sql)
            out[name] = cur.fetchone()[0]
    return out


def num(v):
    if v is None:
        return None
    return int(v) if isinstance(v, (int, decimal.Decimal)) else float(v)


def bench_baseline():
    """4-C1 基准结果的独立基线: 逐批次在 PG / MySQL 各算一遍, 再在 Python 里做关联。

    平台 SQL 是 f × i 展开后聚合, 所以 sum(qty) 要乘该批次的检验条数; 基线照同一口径算。
    """
    import psycopg2
    import pymysql
    pg = psycopg2.connect(**{**PG_LOCAL, "dbname": "demo_erp"})
    with pg, pg.cursor() as cur:
        cur.execute("select array_agg(order_no) from sales_order")
        order_nos = cur.fetchone()[0]
    pg.close()
    pg = psycopg2.connect(**{**PG_LOCAL, "dbname": "demo_qms"})
    with pg, pg.cursor() as cur:
        cur.execute("""select batch_no, count(*), sum(qty) from bench_field_feedback
                       where order_no = any(%s) group by batch_no""", (order_nos,))
        fb = {r[0]: (int(r[1]), int(r[2])) for r in cur.fetchall()}
        cur.execute("select count(distinct order_no) from bench_field_feedback where order_no = any(%s)",
                    (order_nos,))
        orders = cur.fetchone()[0]
    pg.close()
    my = pymysql.connect(**MY_LOCAL)
    with my, my.cursor() as cur:
        cur.execute("select batch_no, count(*), sum(is_pass = 0) from bench_qc_inspection group by batch_no")
        ins = {r[0]: (int(r[1]), int(r[2])) for r in cur.fetchall()}
    joined = [(n, q, ins[b][0], ins[b][1]) for b, (n, q) in fb.items() if b in ins]
    return {"matched": sum(n * i for n, _, i, _ in joined),
            "feedback_qty": sum(q * i for _, q, i, _ in joined),
            "failed_inspections": sum(n * f for n, _, _, f in joined),
            "orders": int(orders)}


def pct(values, q):
    """线性插值分位数 (与 p50/p95 常用口径一致)。"""
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    pos = (len(s) - 1) * q / 100.0
    lo, hi = int(pos), min(int(pos) + 1, len(s) - 1)
    frac = pos - lo
    return round(s[lo] + (s[hi] - s[lo]) * frac, 1)


def timed(fn, runs):
    ms, first = [], None
    for _ in range(runs):
        t0 = dt.datetime.now()
        r = fn()
        ms.append(round((dt.datetime.now() - t0).total_seconds() * 1000, 1))
        if first is None:
            first = r
    return {"runs": runs, "ms_sorted_head": sorted(ms)[:3], "p50": pct(ms, 50),
            "p95": pct(ms, 95), "max": max(ms), "min": min(ms), "samples_ms": ms,
            "first_result": first}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:3110")
    ap.add_argument("--runs", type=int, default=RUNS_DEFAULT)
    ap.add_argument("--out", default="docs/acceptance/evidence/closure/federation-perf.json")
    args = ap.parse_args()
    call = client(args.base)

    volumes = row_counts()
    print("逐源真实行数:", json.dumps(volumes, ensure_ascii=False))
    bench_rows = {k: volumes.pop(k) for k in BENCH_VOLUME_QUERIES}

    bench = timed(lambda: call("POST", "/federation/preview",
                               {"sql": " ".join(BENCH_JOIN.split()),
                                "sources": ["erp", "mes", "qms"], "limit": 10}), args.runs)
    print("4-C1 万行级三源关联:", json.dumps({k: v for k, v in bench.items() if k != "samples_ms"},
                                       ensure_ascii=False))

    big = timed(lambda: call("POST", "/federation/preview",
                             {"sql": " ".join(BIG_JOIN.split()),
                              "sources": ["erp", "mes", "qms"], "limit": 10}), args.runs)
    print("erp×qms×mes 三源关联:", json.dumps({k: v for k, v in big.items() if k != "samples_ms"},
                                       ensure_ascii=False))

    _, views = call("GET", "/federation/views")
    items = views.get("items", views) if isinstance(views, dict) else views
    by_code = {v.get("code"): v for v in items}
    graph_runs = {}
    for code in VIEW_CODES:
        v = by_code.get(code)
        if not v:
            print(f"跳过 {code}: 未找到已保存视图")
            continue
        params = {p: PARAM_SAMPLES[p] for p in (v.get("params") or [])}
        assert all(p in PARAM_SAMPLES for p in (v.get("params") or [])), (code, v.get("params"))
        graph_runs[code] = timed(
            lambda vid=v["id"], params=params: call("POST", f"/federation/views/{vid}/query",
                                                    {"limit": 2000, "params": params}),
            args.runs)
        print(f"视图 {code} ({'/'.join(v.get('sources', []))}) 参数 {params}:",
              json.dumps({k: x for k, x in graph_runs[code].items() if k != "samples_ms"},
                         ensure_ascii=False))

    graph_only = timed(lambda: call("POST", "/federation/preview",
                                    {"sql": " ".join(GRAPH_VIEW_SQL.split()),
                                     "sources": ["trace", "eam"], "limit": 10}), args.runs)
    print("trace×eam 图+表:", json.dumps({k: v for k, v in graph_only.items() if k != "samples_ms"},
                                  ensure_ascii=False))

    for name, c in ([("4-C1 万行级三源", bench), ("erp×qms×mes", big), ("trace×eam", graph_only)]
                    + list(graph_runs.items())):
        assert c["first_result"][0] == 200, (name, c["first_result"])

    baseline = bench_baseline()
    row = bench["first_result"][1]["rows"][0]
    got = {"matched": num(row[0]), "feedback_qty": num(row[1]),
           "failed_inspections": num(row[2]), "orders": num(row[3])}
    bench_ok = got == baseline
    if not bench_ok:
        print("基线不一致:", json.dumps({"platform": got, "baseline": baseline}, ensure_ascii=False))

    p95_all = [bench["p95"], big["p95"]] + [g["p95"] for g in graph_runs.values()] + [graph_only["p95"]]
    verdict = {
        "latency_p95_le_5s": all(x is not None and x <= 5000 for x in p95_all),
        "each_source_ge_10k_rows": min(bench_rows.values()) >= 10000,
        "bench_result_matches_driver_baseline": bench_ok,
        "note": "4-C1 用独立基准表 (erp.sales_order 14,646 + qms.bench_field_feedback 20,000 + "
                "mes.bench_qc_inspection 60,000) 跑三源关联, 聚合结果与逐批次驱动直连基线逐项一致; "
                f"延迟为每用例 {args.runs} 轮实测 P95。业务演示库仍是千行级, 单独列在 "
                "source_row_counts, 不用基准表冒充业务数据。"
    }
    body = {"indicator": "指标4 4-C1 跨源查询性能实测", "base": args.base,
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "runs_per_case": args.runs, "source_row_counts": volumes,
            "bench_row_counts": bench_rows, "bench_baseline": baseline,
            "bench_seed": "tools/seed_perf_volume.py",
            "cases": {"bench_3_source_10k_join": bench, "relational_3_source_big_join": big,
                      "saved_views": graph_runs, "graph_x_relational": graph_only},
            "verdict": verdict}
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(body, f, ensure_ascii=False, indent=2)
    print("写入", args.out, json.dumps(verdict, ensure_ascii=False))


if __name__ == "__main__":
    main()
