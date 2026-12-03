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
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

RUNS_DEFAULT = 20
MIN_RUNS_FOR_ACCEPTANCE = 20
VIEW_CODES = ("trace_eam_wms_alarm_out", "trace_graph_quality")
# 视图里的过滤条件在保存时变成了命名参数 ($f0); 性能实测固定用同一组参数值, 保证逐次可比
PARAM_SAMPLES = {"f0": "3"}

# 与 demo/generate_sources.py / demo/generate.py 一致的靶库连接 (口令仅本机演示用)
ZZ_PW = os.environ.get("ZZ_PASSWORD", "zztest1234")
RO_PW = os.environ.get("ASKDATA_RO_PASSWORD", "askdata_ro")
PG_LOCAL = {"host": os.environ.get("PERF_PG_HOST", "127.0.0.1"),
            "port": int(os.environ.get("PERF_PG_PORT", "55432")), "user": "askdata_ro", "password": RO_PW}
MY_LOCAL = {"host": os.environ.get("PERF_MYSQL_HOST", "127.0.0.1"),
            "port": int(os.environ.get("PERF_MYSQL_PORT", "53306")), "user": "askdata_ro", "password": RO_PW,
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
            with opener.open(req, timeout=45) as response:
                raw = response.read().decode("utf-8")
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            raw = error.read().decode("utf-8")
            return error.code, json.loads(raw) if raw else None
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            return 0, {"error": {"code": type(error).__name__}}

    status, result = call("POST", "/auth/login", {"username": username, "password": password})
    assert status == 200, result
    return call


def row_counts(bench_only=False):
    import psycopg2
    import pymysql
    out = {}
    queries = BENCH_VOLUME_QUERIES if bench_only else {**VOLUME_QUERIES, **BENCH_VOLUME_QUERIES}
    for name, (kind, dbname, sql) in queries.items():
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


def verify_baseline_sources(call):
    """拒绝拿不同数据库的直连结果作为平台查询的基准。"""
    status, body = call("GET", "/datasources")
    if status != 200:
        raise RuntimeError(f"无法读取平台数据源配置: HTTP {status}")
    items = body.get("items", body) if isinstance(body, dict) else body
    actual = {item.get("code"): item for item in items}
    expected = {
        "erp": ("postgresql", PG_LOCAL["host"], PG_LOCAL["port"], "demo_erp"),
        "qms": ("postgresql", PG_LOCAL["host"], PG_LOCAL["port"], "demo_qms"),
        "mes": ("mysql", MY_LOCAL["host"], MY_LOCAL["port"], MY_LOCAL["database"]),
    }
    for name, wanted in expected.items():
        item = actual.get(name) or {}
        conn = item.get("conn") or {}
        got = (item.get("type"), conn.get("host"), conn.get("port"), conn.get("database"))
        if got != wanted:
            raise RuntimeError(f"{name} 平台数据源与基准目标不一致: {got!r} != {wanted!r}")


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


class BenchmarkError(RuntimeError):
    def __init__(self, message, *, iteration, samples_ms, iterations=None, http_status=None, error_code=None):
        super().__init__(message)
        self.iteration = iteration
        self.samples_ms = samples_ms
        self.iterations = iterations or []
        self.http_status = http_status
        self.error_code = error_code


def docker_memory_available_mib(container):
    """只读目标容器所在 Linux 虚拟机的 MemAvailable，不读取容器进程信息。"""
    try:
        result = subprocess.run(["docker", "exec", container, "cat", "/proc/meminfo"],
                                check=True, capture_output=True, text=True, timeout=10)
        values = {line.split(":", 1)[0]: line.split(":", 1)[1].strip().split()[0]
                  for line in result.stdout.splitlines() if ":" in line}
        return int(values["MemAvailable"]) // 1024
    except (OSError, subprocess.SubprocessError, KeyError, ValueError, IndexError) as exc:
        raise RuntimeError("无法读取 Docker 虚拟机可用内存") from exc


def proc_memory_available_mib():
    """读取当前 Linux 内核报告的可用内存；不代表容器自身的 cgroup 余量。"""
    try:
        with open('/proc/meminfo', encoding='ascii') as f:
            return int(next(line.split()[1] for line in f if line.startswith('MemAvailable:'))) // 1024
    except (OSError, ValueError, IndexError, StopIteration) as exc:
        raise RuntimeError('无法读取 Linux 可用内存') from exc


def timed(fn, runs, resource_guard=None):
    ms, first, iterations = [], None, []
    for index in range(runs):
        available_mib = None
        if resource_guard:
            try:
                available_mib = resource_guard()
            except RuntimeError as error:
                iterations.append({"iteration": index + 1, "stage": "resource_guard", "message": str(error)})
                raise BenchmarkError(str(error), iteration=index + 1, samples_ms=ms,
                                     iterations=iterations, error_code="resource.guard") from error
        t0 = time.monotonic()
        r = fn()
        elapsed = round((time.monotonic() - t0) * 1000, 1)
        if r[0] != 200 or not isinstance(r[1], dict) or "rows" not in r[1]:
            error = r[1].get("error", {}) if isinstance(r[1], dict) else {}
            code = error.get("code") if isinstance(error, dict) else None
            iterations.append({"iteration": index + 1, "http_status": r[0], "elapsed_ms": elapsed,
                               "error_code": code, "available_memory_mib": available_mib})
            raise BenchmarkError(f"第 {index + 1} 轮查询失败，HTTP {r[0]}，不计入性能数据",
                                 iteration=index + 1, samples_ms=ms, iterations=iterations,
                                 http_status=r[0], error_code=code)
        canonical = json.dumps({"rows": r[1]["rows"], "columns": r[1].get("columns")},
                               ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        iterations.append({"iteration": index + 1, "http_status": r[0], "elapsed_ms": elapsed,
                           "result_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
                           "available_memory_mib": available_mib})
        if first is None:
            first = r
        elif r[1]["rows"] != first[1]["rows"] or r[1].get("columns") != first[1].get("columns"):
            raise BenchmarkError(f"第 {index + 1} 轮结果与首轮不一致，不计入性能数据",
                                 iteration=index + 1, samples_ms=ms, iterations=iterations, http_status=r[0])
        ms.append(elapsed)
    return {"runs": runs, "ms_sorted_head": sorted(ms)[:3], "p50": pct(ms, 50),
            "p95": pct(ms, 95), "max": max(ms), "min": min(ms), "samples_ms": ms,
            "iterations": iterations, "first_result": first}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:3110")
    ap.add_argument("--runs", type=int, default=RUNS_DEFAULT)
    ap.add_argument("--out", default="docs/acceptance/evidence/closure/federation-perf.json")
    ap.add_argument("--bench-only", action="store_true", help="只运行 4-C1 三源万行级基准")
    memguard = ap.add_mutually_exclusive_group()
    memguard.add_argument("--docker-memory-guard", metavar="CONTAINER",
                    help="每轮前读取该容器所在 Docker 虚拟机的可用内存；不可读取或不足时中止")
    memguard.add_argument("--proc-memory-guard", action="store_true",
                          help="每轮读取当前 Linux 内核的 /proc/meminfo；不反映容器 cgroup 余量")
    ap.add_argument("--min-docker-available-mib", type=int, default=1536,
                    help="Docker 虚拟机可用内存下限 MiB；默认 1536")
    args = ap.parse_args()
    if args.runs < 1 or args.min_docker_available_mib < 1:
        ap.error("--runs 和 --min-docker-available-mib 必须大于零")
    def resource_guard():
        available = (proc_memory_available_mib() if args.proc_memory_guard
                     else docker_memory_available_mib(args.docker_memory_guard))
        if available < args.min_docker_available_mib:
            raise RuntimeError(f"Docker 虚拟机可用内存仅 {available} MiB，低于 "
                               f"{args.min_docker_available_mib} MiB，已停止性能测试")
        return available
    guard = resource_guard if args.docker_memory_guard or args.proc_memory_guard else None
    guard_info = ({"enabled": True, "container": args.docker_memory_guard,
                   "source": "proc_meminfo" if args.proc_memory_guard else "docker_exec_meminfo",
                   "min_available_mib": args.min_docker_available_mib} if guard else {"enabled": False})
    call = client(args.base, os.environ.get("PERF_USER", "admin"), os.environ.get("PERF_PASSWORD", "demo123"))
    verify_baseline_sources(call)

    volumes = row_counts(bench_only=args.bench_only)
    print("逐源真实行数:", json.dumps(volumes, ensure_ascii=False))
    bench_rows = {k: volumes.pop(k) for k in BENCH_VOLUME_QUERIES}

    completed = {}
    def run_case(name, fn):
        try:
            result = timed(fn, args.runs, guard)
            completed[name] = {k: v for k, v in result.items() if k != "first_result"}
            return result
        except BenchmarkError as error:
            failure = {"indicator": "跨源查询性能实测", "base": args.base, "failed_case": name,
                       "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                       "status": "failed", "requested_runs": args.runs,
                       "successful_runs": len(error.samples_ms), "failed_iteration": error.iteration,
                       "http_status": error.http_status, "error_code": error.error_code,
                       "samples_ms": error.samples_ms, "iterations": error.iterations, "message": str(error),
                       "completed_cases": completed, "resource_guard": guard_info}
            os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(failure, f, ensure_ascii=False, indent=2)
            print("性能测试失败，已保存部分结果:", args.out, str(error))
            raise
    try:
        bench = run_case("bench_3_source_10k_join", lambda: call("POST", "/federation/preview",
                         {"sql": " ".join(BENCH_JOIN.split()), "sources": ["erp", "mes", "qms"], "limit": 10}))
    except BenchmarkError:
        return 1
    print("4-C1 万行级三源关联:", json.dumps({k: v for k, v in bench.items()
                                               if k not in ("samples_ms", "iterations", "first_result")},
                                       ensure_ascii=False))

    if args.bench_only:
        baseline = bench_baseline()
        row = bench["first_result"][1]["rows"][0]
        got = {"matched": num(row[0]), "feedback_qty": num(row[1]),
               "failed_inspections": num(row[2]), "orders": num(row[3])}
        verdict = {"measurement_sufficient": args.runs >= MIN_RUNS_FOR_ACCEPTANCE,
                   "bench_p95_le_5s": (bench["p95"] <= 5000 if args.runs >= MIN_RUNS_FOR_ACCEPTANCE else None),
                   "each_source_ge_10k_rows": min(bench_rows.values()) >= 10000,
                   "bench_result_matches_driver_baseline": got == baseline}
        body = {"indicator": "4-C1 三源万行级基准", "base": args.base,
                "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "runs_per_case": args.runs, "bench_row_counts": bench_rows, "bench_baseline": baseline,
                "case": bench, "verdict": verdict, "resource_guard": guard_info}
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(body, f, ensure_ascii=False, indent=2)
        print("写入", args.out, json.dumps(verdict, ensure_ascii=False))
        return 0 if all(verdict.values()) else 1

    try:
        big = run_case("relational_3_source_big_join", lambda: call("POST", "/federation/preview",
                       {"sql": " ".join(BIG_JOIN.split()), "sources": ["erp", "mes", "qms"], "limit": 10}))
    except BenchmarkError:
        return 1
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
        try:
            graph_runs[code] = run_case(code, lambda vid=v["id"], params=params:
                                        call("POST", f"/federation/views/{vid}/query", {"limit": 2000, "params": params}))
        except BenchmarkError:
            return 1
        print(f"视图 {code} ({'/'.join(v.get('sources', []))}) 参数 {params}:",
              json.dumps({k: x for k, x in graph_runs[code].items() if k != "samples_ms"},
                         ensure_ascii=False))

    try:
        graph_only = run_case("graph_x_relational", lambda: call("POST", "/federation/preview",
                              {"sql": " ".join(GRAPH_VIEW_SQL.split()), "sources": ["trace", "eam"], "limit": 10}))
    except BenchmarkError:
        return 1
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
        "measurement_sufficient": args.runs >= MIN_RUNS_FOR_ACCEPTANCE,
        "latency_p95_le_5s": (all(x is not None and x <= 5000 for x in p95_all)
                              if args.runs >= MIN_RUNS_FOR_ACCEPTANCE else None),
        "bench_p95_le_5s": (bench["p95"] is not None and bench["p95"] <= 5000
                             if args.runs >= MIN_RUNS_FOR_ACCEPTANCE else None),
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
            "verdict": verdict, "resource_guard": guard_info}
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(body, f, ensure_ascii=False, indent=2)
    print("写入", args.out, json.dumps(verdict, ensure_ascii=False))
    return 0 if all(verdict[k] for k in ("measurement_sufficient", "latency_p95_le_5s", "bench_p95_le_5s",
                                         "each_source_ge_10k_rows", "bench_result_matches_driver_baseline")) else 1


if __name__ == "__main__":
    sys.exit(main() or 0)
