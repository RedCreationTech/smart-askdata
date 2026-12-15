"""编译器单测 (07 §5): 用 20 个验收用例的 **期望计划** 直接编译、过 Guard、执行, 与黄金 SQL 结果比对。

隔离 LLM, 专测确定性部分: 这里失败 = 编译器/语义模型的 bug。
"""
import pytest

from askdata.compiler import guard
from askdata.compiler.compile import compile_plan
from askdata.compiler.execute import _norm, execute
from askdata.eval.compare import compare
from askdata.plan.models import Filter
from askdata.plan.validate import parse_plan, validate
from conftest import AS_OF, ROOT

GOLDEN_CASES = ["Q01", "Q02", "Q03", "Q04", "Q05", "Q06", "Q07", "Q08", "Q09", "Q10", "Q11", "Q12",
                "Q13", "Q14", "Q15", "Q16", "Q17", "Q18", "N03", "N05"]

INJECTED = {"N03": [Filter(ref="dim.region", op="in", values=["华东大区"])]}


def _golden(conns, spec):
    g = spec["golden"]
    conn = conns.connect(g["datasource"], 30000)
    try:
        with conn.cursor() as cur:
            cur.execute(g["sql"].replace("%", "%%"))
            return [[_norm(v) for v in r] for r in cur.fetchall()]
    finally:
        conn.close()


@pytest.mark.db
@pytest.mark.parametrize("code", GOLDEN_CASES)
def test_expected_plan_matches_golden(code, model, plans, acceptance, conns):
    plan = parse_plan(plans[code])
    assert validate(plan, model) == []
    injected = INJECTED.get(code, [])
    compiled = compile_plan(model, plan, AS_OF, injected)

    bases = [model.metric_dataset(a) for m in plan.metrics for a in model.atomic_metrics(m.ref)] or [plan.detail.entity]
    ctx = guard.context_for(model, bases, injected, max_limit=50000)
    guard.check(compiled.sql, compiled.dialect, ctx, compiled.params)

    result = execute(compiled, conns)
    spec = acceptance[code]
    expected = _golden(conns, spec)
    cmp = {"mode": "ordered", "numeric_tolerance": 1e-4, **spec.get("compare", {})}

    names = [c["name"] for c in result.columns]
    sort_cols = [names.index(o.ref.split(".", 1)[1]) for o in plan.order_by if o.ref.split(".", 1)[1] in names]
    key = [names.index(k) for k in cmp.get("key", [])] or None
    ok, diff = compare(result.rows, expected, cmp["mode"], cmp["numeric_tolerance"], cmp.get("ties"), key, sort_cols)
    assert ok, f"{code}: {diff}\nSQL: {compiled.sql}\nparams: {compiled.params}"
    if code == "N03":
        assert [r[0] for r in result.rows] == ["华东大区"]


def test_compile_is_deterministic(model, plans):
    for code in GOLDEN_CASES:
        p = parse_plan(plans[code])
        a = compile_plan(model, p, AS_OF, INJECTED.get(code))
        b = compile_plan(model, p, AS_OF, INJECTED.get(code))
        assert a.sql == b.sql and a.params == b.params


def test_mysql_dialect_has_no_full_outer_join(model, plans):
    for code in ("Q14", "Q15", "Q16", "Q17"):
        c = compile_plan(model, parse_plan(plans[code]), AS_OF)
        assert c.dialect == "mysql" and "FULL" not in c.sql.upper()


def test_dameng_dialect_quotes_identifiers_and_month_bucket():
    import datetime as dt
    import json
    from askdata.semantic.model import SemanticModel

    zj = SemanticModel(json.loads((ROOT / "demo/zhongji/semantic_model.json").read_text(encoding="utf-8")))
    plan = parse_plan({
        "version": "1.0", "intent": "metric_query", "question": "今年每月营收", "release_id": 1,
        "metrics": [{"ref": "metric.zj_revenue"}], "dimensions": [],
        "time": {"dimension": None, "range": {"type": "to_date", "unit": "year"}, "grain": "month"},
        "filters": [], "compare": [], "having": [], "order_by": [], "limit": 100,
        "detail": None, "clarify": None, "reject": None, "assumptions": [], "evidence": [],
    })
    assert validate(plan, zj) == []
    c = compile_plan(zj, plan, dt.date(2026, 12, 14))
    assert c.dialect == "postgres"
    assert "TRUNC(" in c.sql and "'MM'" in c.sql
    assert '"ZHONGJI"."settlement_bill"' in c.sql and '"zj_revenue"' in c.sql


@pytest.mark.db
def test_three_group_ratio_union_types_null_placeholders(conns):
    """两个跨 3 张事实表的比率同查时, 前两个分支的占位 NULL 必须显式转型, 不能被 PG 推成 text。"""
    import datetime as dt
    import json
    from askdata.semantic.model import SemanticModel

    zj = SemanticModel(json.loads((ROOT / "demo/zhongji/semantic_model.json").read_text(encoding="utf-8")))
    plan = parse_plan({
        "version": "1.0", "intent": "metric_query", "question": "开机率和空间利用率", "release_id": 1,
        "metrics": [{"ref": "metric.zj_equip_utilization"}, {"ref": "metric.zj_space_utilization"}],
        "dimensions": [{"ref": "dim.zj_eam_lab_name"}],
        "time": {"dimension": None, "range": {"type": "to_date", "unit": "year"}, "grain": None},
        "filters": [], "compare": [], "having": [], "order_by": [{"ref": "metric.zj_equip_utilization", "dir": "desc"}],
        "limit": 100, "detail": None, "clarify": None, "reject": None, "assumptions": [], "evidence": [],
    })
    assert validate(plan, zj) == []
    c = compile_plan(zj, plan, dt.date(2026, 12, 14))
    assert "CAST(NULL AS DOUBLE PRECISION)" in c.sql
    ctx = guard.context_for(zj, ["ds.zj_equip_run_log", "ds.zj_equip_schedule", "ds.zj_space_usage_log"], [], max_limit=50000)
    guard.check(c.sql, c.dialect, ctx, c.params)
    r = execute(c, conns)
    assert r.row_count == 8
    assert r.rows[0][0] == "新能源检测室" and abs(r.rows[0][1] - 0.5531365154306771) < 1e-6


def test_truncation_flag(model, plans, conns):
    p = parse_plan({**plans["Q05"], "limit": 3})
    r = execute(compile_plan(model, p, AS_OF), conns)
    assert r.row_count == 3 and r.truncated


def test_value_labels_applied(model, plans, conns):
    raw = {**plans["Q18"]}
    raw["detail"] = {**raw["detail"], "fields": ["dim.batch_no", "dim.batch_status"]}
    r = execute(compile_plan(model, parse_plan(raw), AS_OF), conns)
    assert r.rows and all(row[1] == "拒收" for row in r.rows)


def test_outlier_warning_on_return_rate(model, plans, conns):
    r = execute(compile_plan(model, parse_plan(plans["Q08"]), AS_OF), conns)
    assert "outlier:return_rate" in r.warnings
