"""端到端评测的逐项检查 (07 §4), 供 Core 的评测运行调用 (/internal/v1/eval/check)。

Core 按真实问数链路 (规划 → 审批 → 执行 → 叙述) 跑完一个用例后, 把实际结果交给这里:
intent / plan (子集匹配) / clarify / reject / approved (行级注入) / result (与黄金 SQL 比对) / result_rows / chart。
“是否执行了 SQL” 与 “追溯是否完整” 由 Core 自己检查 (它有审计日志与 query_run)。
"""
from __future__ import annotations

import datetime as dt
from typing import Optional

import yaml

from askdata.compiler.execute import _norm
from askdata.eval.compare import compare
from askdata.eval.plan_check import check_plan

CHART_ALIASES = {"kpi": {"kpi", "number", "stat"}, "line": {"line"}, "bar": {"bar", "hbar", "column", "grouped_bar"},
                 "table": {"table"}, "pie": {"pie"}}


def parse_cases(text: str) -> list[dict]:
    """acceptance.yaml 格式 → 规范化用例列表 (合并 defaults 与顶层 as_of)。"""
    spec = yaml.safe_load(text) or {}
    defaults = spec.get("defaults", {})
    as_of = str(spec.get("as_of") or dt.date.today())
    out = []
    for c in (spec.get("cases") or []) + (spec.get("guards") or []):
        if not c.get("code") or not c.get("question") or not c.get("expect"):
            raise ValueError(f"用例缺少 code / question / expect: {c.get('code') or c.get('question')}")
        golden = c.get("golden") or {}
        out.append({"code": str(c["code"]), "title": c.get("title"), "question": c["question"],
                    "as_user": c.get("as_user", defaults.get("as_user", "admin")),
                    "as_of": str(c.get("as_of", as_of)), "history": c.get("history", []),
                    "tags": c.get("tags", []), "expect": c["expect"],
                    "compare": {**defaults.get("compare", {}), **c.get("compare", {})},
                    "golden_sql": golden.get("sql"), "golden_datasource": golden.get("datasource")})
    codes = [c["code"] for c in out]
    dup = sorted({x for x in codes if codes.count(x) > 1})
    if dup:
        raise ValueError(f"用例编号重复: {', '.join(dup)}")
    return out


def _check(name: str, fails: list[str], detail: Optional[dict] = None) -> dict:
    return {"name": name, "ok": not fails, "message": "; ".join(fails), **({"detail": detail} if detail else {})}


def _golden_rows(conns, datasource: str, sql: str) -> list[list]:
    conn = conns.connect(datasource, 30000)
    try:
        with conn.cursor() as cur:
            cur.execute(sql.replace("%", "%%"))
            return [[_norm(v) for v in r] for r in cur.fetchall()]
    finally:
        conn.close()


def check_run(conns, expect: dict, actual: dict, as_of: dt.date, compare_opts: Optional[dict] = None,
              golden: Optional[dict] = None) -> list[dict]:
    """actual: {intent, plan, approved, clarify, reject, result{columns, rows}, chart}。"""
    checks: list[dict] = []
    intent = actual.get("intent")
    exp_intent = expect.get("intent")
    checks.append(_check("intent", [] if not exp_intent or exp_intent == intent
                         else [f"期望 {exp_intent}, 实际 {intent}"]))
    plan = actual.get("plan") or {}

    if expect.get("plan"):
        fails = check_plan({"plan": expect["plan"]}, plan, as_of) if plan else ["没有计划"]
        checks.append(_check("plan", fails))
    if expect.get("clarify"):
        fails = check_plan({"clarify": expect["clarify"]}, {"clarify": actual.get("clarify") or plan.get("clarify")}, as_of)
        checks.append(_check("clarify", fails))
    if expect.get("reject"):
        r = actual.get("reject") or plan.get("reject") or {}
        want = expect["reject"].get("reason")
        checks.append(_check("reject", [] if r.get("reason") == want else [f"期望 {want}, 实际 {r.get('reason')}"]))
    if expect.get("approved"):
        want = expect["approved"].get("injected_filters", [])
        got = (actual.get("approved") or {}).get("injected_filters", [])
        norm = lambda fs: sorted((f["ref"], f["op"], tuple(sorted(map(str, f.get("values", []))))) for f in fs)  # noqa: E731
        fails = [] if all(w in norm(got) for w in norm(want)) else [f"期望注入 {norm(want)}, 实际 {norm(got)}"]
        checks.append(_check("row_policy", fails))

    result = actual.get("result") or {}
    rows = result.get("rows") or []
    if "result_rows" in expect:
        checks.append(_check("result_rows", [] if len(rows) == expect["result_rows"]
                             else [f"期望 {expect['result_rows']} 行, 实际 {len(rows)} 行"]))
    if golden and golden.get("sql") and intent in ("metric_query", "detail_query"):
        try:
            expected = _golden_rows(conns, golden["datasource"], golden["sql"])
            cmp = {"mode": "ordered", "numeric_tolerance": 1e-4, **(compare_opts or {})}
            names = [c["name"] if isinstance(c, dict) else str(c) for c in result.get("columns") or []]
            sort_cols = [names.index(o["ref"].split(".", 1)[1]) for o in plan.get("order_by", [])
                         if o["ref"].split(".", 1)[1] in names]
            key = [names.index(k) for k in cmp.get("key", []) if k in names] or None
            ok, diff = compare(rows, expected, cmp["mode"], cmp["numeric_tolerance"], cmp.get("ties"), key, sort_cols)
            checks.append(_check("result", [] if ok else [diff],
                                 None if ok else {"expected_head": expected[:5], "actual_head": rows[:5],
                                                  "expected_rows": len(expected), "actual_rows": len(rows)}))
        except Exception as e:  # noqa: BLE001  黄金 SQL 本身出错也要在报告里看到
            checks.append(_check("result", [f"黄金 SQL 执行失败: {e}"]))
    if expect.get("chart") and actual.get("chart"):
        want, got = expect["chart"], actual["chart"]
        checks.append(_check("chart", [] if got in CHART_ALIASES.get(want, {want}) else [f"期望 {want}, 实际 {got}"]))
    return checks
