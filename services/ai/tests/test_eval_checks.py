"""端到端评测的逐项检查 (07 §4): 用例解析、各项检查、黄金 SQL 比对。"""
import datetime as dt

import pytest

from askdata.eval import checks
from conftest import ROOT

AS_OF = dt.date(2026, 9, 23)


def test_parse_demo_acceptance():
    cases = checks.parse_cases((ROOT / "demo/acceptance.yaml").read_text(encoding="utf-8"))
    by = {c["code"]: c for c in cases}
    assert len(cases) == 25 and by["Q01"]["as_user"] == "admin" and by["N03"]["as_user"] == "zhangwei"
    assert by["Q01"]["compare"]["mode"] == "ordered" and by["Q01"]["golden_datasource"] == "erp"
    assert by["N01"]["expect"]["sql_executed"] is False and by["N01"]["golden_sql"] is None
    with pytest.raises(ValueError):
        checks.parse_cases("cases:\n  - {code: A, question: x, expect: {intent: reject}}\n  - {code: A, question: y, expect: {intent: reject}}")


def test_checks_without_database():
    plan = {"metrics": [{"ref": "metric.sales_revenue"}], "dimensions": [], "filters": [],
            "time": {"dimension": None, "range": {"type": "relative", "unit": "month", "offset": -1, "count": 1}, "grain": None}}
    expect = {"intent": "metric_query", "chart": "kpi",
              "plan": {"metrics": ["metric.sales_revenue"], "time": {"start": "2026-08-01", "end": "2026-09-01"}}}
    ok = checks.check_run(None, expect, {"intent": "metric_query", "plan": plan, "chart": "kpi"}, AS_OF)
    assert [c["name"] for c in ok] == ["intent", "plan", "chart"] and all(c["ok"] for c in ok)
    bad = checks.check_run(None, expect, {"intent": "metric_query", "plan": {**plan, "metrics": [{"ref": "metric.sales_qty"}]},
                                          "chart": "line"}, AS_OF)
    assert [c["name"] for c in bad if not c["ok"]] == ["plan", "chart"]
    rej = checks.check_run(None, {"intent": "reject", "reject": {"reason": "policy_denied"}},
                           {"intent": "reject", "reject": {"reason": "policy_denied"}}, AS_OF)
    assert all(c["ok"] for c in rej)
    rp = checks.check_run(None, {"intent": "metric_query", "approved": {"injected_filters": [{"ref": "dim.region", "op": "in", "values": ["华东大区"]}]}},
                          {"intent": "metric_query", "approved": {"injected_filters": []}}, AS_OF)
    assert not next(c for c in rp if c["name"] == "row_policy")["ok"]


@pytest.mark.db
def test_result_compared_with_golden_sql(conns):
    golden = {"datasource": "erp", "sql": "SELECT region_name FROM region ORDER BY region_name"}
    rows = checks._golden_rows(conns, "erp", golden["sql"])
    good = checks.check_run(conns, {"intent": "metric_query"},
                            {"intent": "metric_query", "result": {"columns": [{"name": "region"}], "rows": rows}}, AS_OF, {}, golden)
    assert next(c for c in good if c["name"] == "result")["ok"]
    bad = checks.check_run(conns, {"intent": "metric_query"},
                           {"intent": "metric_query", "result": {"columns": [{"name": "region"}], "rows": rows[1:]}}, AS_OF, {}, golden)
    r = next(c for c in bad if c["name"] == "result")
    assert not r["ok"] and "行数不同" in r["message"] and r["detail"]["expected_rows"] == len(rows)
