import datetime as dt

from askdata.compiler.compile import compile_plan
from askdata.compiler.execute import execute
from askdata.narrate import chart_spec, narrate, numbers_supported, window_label
from askdata.plan.validate import parse_plan
from conftest import AS_OF


def _run(model, plans, conns, code):
    p = plans[code]
    c = compile_plan(model, parse_plan(p), AS_OF)
    r = execute(c, conns).to_dict()
    r["windows"] = c.windows
    return p, r


def test_window_labels():
    assert window_label(["2026-08-01", "2026-09-01"]) == "2026年8月"
    assert window_label(["2026-04-01", "2026-07-01"]) == "2026年Q2"
    assert window_label(["2025-01-01", "2026-01-01"]) == "2025年"
    assert window_label(["2026-01-01", "2026-09-24"]) == "2026年1月1日–9月23日"


def test_yoy_narrative_numbers_are_supported(model, plans, conns):
    p, r = _run(model, plans, conns, "Q04")
    out = narrate(model, p, r)
    assert "250.4 万元" in out["text"] and "↑29.5%" in out["text"] and "消化类" in out["text"]
    assert numbers_supported(out["text"], r)
    assert out["chart"]["chart_type"] == "bar"


def test_every_acceptance_narrative_passes_number_check(model, plans, conns):
    for code in ["Q01", "Q02", "Q03", "Q05", "Q06", "Q07", "Q09", "Q10", "Q11", "Q12", "Q14", "Q15", "Q16", "Q17", "Q18"]:
        p, r = _run(model, plans, conns, code)
        out = narrate(model, p, r)
        assert numbers_supported(out["text"], r), (code, out["text"])


def test_number_check_rejects_invented_numbers(model, plans, conns):
    p, r = _run(model, plans, conns, "Q04")
    assert not numbers_supported("华东大区销售收入 260.4 万元", r)
    assert not numbers_supported("同比增长 35.0%", r)


def test_chart_types(model, plans, conns):
    assert chart_spec(*_run(model, plans, conns, "Q01"))["chart_type"] == "kpi"
    assert chart_spec(*_run(model, plans, conns, "Q02"))["chart_type"] == "line"
    assert chart_spec(*_run(model, plans, conns, "Q09"))["chart_type"] == "pie"
    assert chart_spec(*_run(model, plans, conns, "Q18"))["chart_type"] == "table"


def test_masked_column_gets_no_drill_followup(model, plans, conns):
    """脱敏的维度列: 叙述用脱敏后的值, 不给 “某某的趋势” 追问 (追问会按脱敏值筛选)。"""
    from askdata import masking
    p, r = _run(model, plans, conns, "Q08")
    plain = narrate(model, p, r)
    assert any(f.endswith("的退货率趋势") and not f.startswith("近") for f in plain["followups"])
    masked = narrate(model, p, masking.apply(r, [{"ref": "dim.customer_name", "mode": "mask"}]))
    assert not any(f.endswith("的退货率趋势") and not f.startswith("近") for f in masked["followups"])
    assert "*" in masked["text"]


def test_detail_answer_uses_value_labels(model, plans, conns):
    """过滤值有 value_labels 时, 结论里显示业务说法 (rejected → 拒收), 不显示存储值。"""
    p, r = _run(model, plans, conns, "Q18")
    out = narrate(model, p, r)
    assert out["text"] == "2026年8月拒收的生产批次共 2 条。", out["text"]
