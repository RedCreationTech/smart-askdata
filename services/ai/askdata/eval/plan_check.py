"""验收用例的计划断言 (07 §4 plan 检查): 期望字段做子集匹配。"""
from __future__ import annotations

import datetime as dt

from askdata.plan import timeutil


def check_plan(expect: dict, plan: dict, as_of: dt.date) -> list[str]:
    fails: list[str] = []
    if expect.get("intent") and plan.get("intent") != expect["intent"]:
        return [f"intent: 期望 {expect['intent']}, 实际 {plan.get('intent')}"]
    ep = expect.get("plan") or {}
    if "metrics" in ep and sorted(ep["metrics"]) != sorted(m["ref"] for m in plan.get("metrics", [])):
        fails.append(f"metrics: 期望 {ep['metrics']}, 实际 {[m['ref'] for m in plan.get('metrics', [])]}")
    if "dimensions" in ep and sorted(ep["dimensions"]) != sorted(d["ref"] for d in plan.get("dimensions", [])):
        fails.append(f"dimensions: 期望 {ep['dimensions']}, 实际 {[d['ref'] for d in plan.get('dimensions', [])]}")
    if "filters" in ep:
        want = {(f["ref"], f["op"], frozenset(map(str, f["values"]))) for f in ep["filters"]}
        got = {(f["ref"], f["op"], frozenset(map(str, f.get("values", [])))) for f in plan.get("filters", [])}
        if want != got:
            fails.append(f"filters: 期望 {sorted(map(str, want))}, 实际 {sorted(map(str, got))}")
    if "compare" in ep and sorted(ep["compare"]) != sorted(c["type"] for c in plan.get("compare", [])):
        fails.append(f"compare: 期望 {ep['compare']}, 实际 {[c['type'] for c in plan.get('compare', [])]}")
    if "limit" in ep and plan.get("limit") != ep["limit"]:
        fails.append(f"limit: 期望 {ep['limit']}, 实际 {plan.get('limit')}")
    if "order_by" in ep:
        want = [(o["ref"], o["dir"]) for o in ep["order_by"]]
        got = [(o["ref"], o.get("dir", "desc")) for o in plan.get("order_by", [])][:len(want)]
        if want != got:
            fails.append(f"order_by: 期望 {want}, 实际 {got}")
    if "time" in ep:
        t = plan.get("time")
        win = timeutil.resolve(t["range"], as_of) if t else None
        got = (win[0].isoformat(), win[1].isoformat()) if win else None
        if got != (ep["time"]["start"], ep["time"]["end"]):
            fails.append(f"time: 期望 {ep['time']['start']}~{ep['time']['end']}, 实际 {got}")
        if "grain" in ep["time"] and (t or {}).get("grain") != ep["time"]["grain"]:
            fails.append(f"grain: 期望 {ep['time']['grain']}, 实际 {(t or {}).get('grain')}")
    if "detail" in ep:
        d = plan.get("detail") or {}
        if d.get("entity") != ep["detail"]["entity"]:
            fails.append(f"detail.entity: 期望 {ep['detail']['entity']}, 实际 {d.get('entity')}")
        missing = set(ep["detail"].get("fields_include", [])) - set(d.get("fields", []))
        if missing:
            fails.append(f"detail.fields 缺少 {sorted(missing)}")
    if "clarify" in expect:
        c = plan.get("clarify") or {}
        if c.get("reason") != expect["clarify"]["reason"]:
            fails.append(f"clarify.reason: 期望 {expect['clarify']['reason']}, 实际 {c.get('reason')}")
        labels = [o["label"] for o in c.get("options", [])]
        for o in expect["clarify"].get("options_include", []):
            if o not in labels:
                fails.append(f"clarify.options 缺少 {o}")
    if "reject" in expect and expect["intent"] == "reject":
        r = plan.get("reject") or {}
        if r.get("reason") != expect["reject"]["reason"]:
            fails.append(f"reject.reason: 期望 {expect['reject']['reason']}, 实际 {r.get('reason')}")
    return fails
