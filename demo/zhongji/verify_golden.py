#!/usr/bin/env python3
"""执行中机实验 acceptance.yaml 的全部黄金 SQL (达梦经 Core JDBC 通道, PG 直连), 可选一键导入并运行端到端评测。

    services/ai/.venv/bin/python demo/zhongji/verify_golden.py
    services/ai/.venv/bin/python demo/zhongji/verify_golden.py --eval
"""
from __future__ import annotations

import argparse
import datetime as dt
import decimal
import json
import os
import sys
import time

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "services", "ai"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from askdata.connectors.jdbc_proxy import ProxyConnection  # noqa: E402
from seed_release import Api, CORE  # noqa: E402

CASE_CODES = [f"ZJQ{i:02d}" for i in range(1, 21)] + [f"ZJN{i:02d}" for i in range(1, 6)]


def dm_conn():
    return ProxyConnection({"code": "zj_lims"}, timeout_ms=30000)


def pg_conn():
    import psycopg2
    return psycopg2.connect(
        host=os.environ.get("ZZ_HOST", "127.0.0.1"),
        port=int(os.environ.get("ZZ_PG_PORT", "15432")),
        dbname=os.environ.get("ZZ_DB", "zz"),
        user=os.environ.get("ZZ_PG_USER", "askdata_ro"),
        password=os.environ.get("ZZ_PG_PASSWORD", os.environ.get("RO_PASSWORD", "askdata_ro")),
    )


def norm(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    return v


def verify_sql(spec, as_json=None):
    conns = {"zj_lims": dm_conn(), "zj_eam": pg_conn()}
    out, failed = {}, 0
    try:
        for case in spec["cases"] + spec.get("guards", []):
            g = case.get("golden")
            if not g:
                print(f"{case['code']:6} {case['expect']['intent']:13} (无黄金 SQL)")
                continue
            cur = conns[g["datasource"]].cursor()
            try:
                cur.execute(g["sql"])
                cols = [d[0] for d in cur.description]
                rows = [[norm(v) for v in r] for r in cur.fetchall()]
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"{case['code']:6} FAIL  {e}")
                continue
            ok = len(rows) > 0 and any(v is not None for v in rows[0])
            failed += 0 if ok else 1
            out[case["code"]] = {"columns": cols, "rows": rows}
            preview = rows[0] if len(rows) == 1 else f"{len(rows)} 行, 首行 {rows[0] if rows else None}"
            print(f"{case['code']:6} {'OK  ' if ok else 'EMPTY'} {g['datasource']:8} {cols}  {preview}")
    finally:
        for c in conns.values():
            c.close()
    if as_json:
        json.dump(out, open(as_json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return failed


def run_eval(yaml_text: str, release_label: str = "zhongji-v1", timeout_s: int = 900) -> int:
    api = Api(CORE)
    st, _ = api.call("POST", "/auth/login", {"username": "admin", "password": "demo123"})
    if st != 200:
        raise RuntimeError(f"admin 登录失败: {st}")
    st, imp = api.call("POST", "/eval/cases-import", {"yaml": yaml_text})
    if st != 200:
        raise RuntimeError(f"导入用例失败: {st} {imp}")
    print(f"用例导入: 共 {imp['total']} 条 (新增 {imp['created']}, 更新 {imp['updated']})")

    _, rels = api.call("GET", "/releases")
    items = rels.get("items", rels if isinstance(rels, list) else [])
    rel = next((r for r in items if r.get("active") and str(r.get("version_label", "")).startswith("zhongji-v")), None) \
        or next((r for r in items if r.get("version_label") == release_label), None)
    if not rel:
        raise RuntimeError(f"找不到版本 {release_label}")
    st, run = api.call("POST", "/eval/runs", {
        "release_id": rel["id"], "case_codes": CASE_CODES, "notes": "中机实验 20+5 黄金验收集"})
    if st not in (200, 201):
        raise RuntimeError(f"启动评测失败: {st} {run}")
    rid = run["id"]
    print(f"评测运行 #{rid} 已启动 (release #{rel['id']}, {run['total']} 条)…")

    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        _, detail = api.call("GET", f"/eval/runs/{rid}")
        status = detail.get("status")
        summary = detail.get("summary") or {}
        if status not in ("running", "pending"):
            print(f"\n评测完成: status={status} 通过 {summary.get('passed')}/{summary.get('total')} "
                  f"耗时 {summary.get('duration_ms', 0) / 1000:.1f}s")
            for r in detail.get("results", []):
                mark = "PASS" if r.get("passed") else "FAIL"
                fails = [f"{c['name']}: {c['message']}" for c in (r.get("checks") or []) if not c.get("ok")]
                print(f"  {r.get('code') or r.get('case_code') or r.get('id'):6} {mark} {r.get('duration_ms', 0):6}ms "
                      + (" | ".join(fails)[:300] if fails else ""))
            return 0 if status == "passed" else 1
        time.sleep(3)
    raise TimeoutError(f"评测超过 {timeout_s}s 未完成")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "acceptance.yaml"))
    ap.add_argument("--json", help="把黄金 SQL 结果写成 JSON")
    ap.add_argument("--eval", action="store_true", help="导入用例并在 Core 上运行端到端评测")
    ap.add_argument("--eval-only", action="store_true", help="跳过黄金 SQL 直查, 只跑端到端评测")
    args = ap.parse_args()

    text = open(args.file, encoding="utf-8").read()
    failed = 0 if args.eval_only else verify_sql(yaml.safe_load(text), args.json)
    if args.eval or args.eval_only:
        failed += run_eval(text)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
