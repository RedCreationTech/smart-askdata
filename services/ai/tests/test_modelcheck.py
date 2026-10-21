"""发布前模型校验与指标试算 (工作区草稿)。"""
import copy
import json

from askdata.modelcheck import check_model
from conftest import ROOT
from test_api import TOKEN, _signed, client  # noqa: F401  (复用 fixture)


def _snap():
    s = json.loads((ROOT / "demo/semantic_model.json").read_text(encoding="utf-8"))
    s.pop("security", None)
    return s


def _metric(snap, ref):
    return next(m for m in snap["metrics"] if m["ref"] == ref)


def test_demo_model_is_valid(conns):
    r = check_model(_snap(), conns, explain=True)
    assert r["ok"], r["errors"]


def test_bad_column_fails_explain(conns):
    s = _snap()
    _metric(s, "metric.sales_qty")["measure"]["expr"] = "qty_typo"
    r = check_model(s, conns, explain=True)
    assert not r["ok"] and r["errors"][0]["ref"] == "metric.sales_qty"
    assert r["errors"][0]["code"] == "model.explain_failed"


def test_subquery_in_expression_is_forbidden(conns):
    s = _snap()
    _metric(s, "metric.sales_qty")["measure"]["expr"] = "(SELECT max(qty) FROM sales_order_line)"
    r = check_model(s, conns, explain=False)
    assert [e["code"] for e in r["errors"]] == ["model.expr_forbidden"]


def test_ratio_cycle_detected():
    s = _snap()
    _metric(s, "metric.sales_revenue").update({"type": "ratio", "numerator": "metric.gross_margin",
                                               "denominator": "metric.sales_qty"})
    r = check_model(s, None, explain=False)
    assert not r["ok"]


def test_preview_with_draft_metric(client):  # noqa: F811
    s = _snap()
    s["metrics"].append({"ref": "metric.net_revenue", "label": "净销售收入", "type": "derived",
                         "expr": "{metric.sales_revenue} - {metric.return_amount}",
                         "format": {"unit": "元"}, "additivity": "additive", "definition_text": "销售收入 − 退货金额"})
    plan = {"version": "1.0", "intent": "metric_query", "question": "试算", "release_id": 1,
            "metrics": [{"ref": "metric.net_revenue"}], "dimensions": [{"ref": "dim.region"}],
            "time": {"dimension": None, "range": {"type": "relative", "unit": "month", "offset": -1, "count": 1}, "grain": None},
            "filters": [], "compare": [], "having": [], "order_by": [{"ref": "metric.net_revenue", "dir": "desc"}],
            "limit": 50, "detail": None, "clarify": None, "reject": None, "assumptions": [], "evidence": [], "confidence": 1.0}
    signed = _signed(plan)
    payload = json.loads(signed["payload"])
    payload["snapshot"] = s
    import hashlib, hmac
    from test_api import KEY
    p = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    signed = {"payload": p, "signature": "hmac-sha256:" + hmac.new(KEY.encode(), p.encode(), hashlib.sha256).hexdigest()}
    r = client.post("/internal/v1/preview", headers=TOKEN, json=signed)
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["rows"]) == 5 and body["chart"]["chart_type"] == "bar"
    assert "净销售收入" in body["text"]


def _signed_preview(plan, snapshot):
    import hashlib, hmac
    from test_api import KEY
    payload = json.loads(_signed(plan)["payload"])
    payload["snapshot"] = snapshot
    p = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {"payload": p, "signature": "hmac-sha256:" + hmac.new(KEY.encode(), p.encode(), hashlib.sha256).hexdigest()}


def test_preview_bad_column_is_422(client):  # noqa: F811
    s = _snap()
    s["metrics"].append({"ref": "metric.bad", "label": "写错列名", "type": "simple",
                         "measure": {"dataset": "ds.sales_line", "agg": "sum", "expr": "amount_incl_tax"},
                         "time_dimension": "dim.order_date"})
    plan = {"version": "1.0", "intent": "metric_query", "question": "试算", "release_id": 1,
            "metrics": [{"ref": "metric.bad"}], "dimensions": [],
            "time": {"dimension": None, "range": {"type": "to_date", "unit": "year"}, "grain": "month"},
            "filters": [], "compare": [], "having": [], "order_by": [],
            "limit": 50, "detail": None, "clarify": None, "reject": None, "assumptions": [], "evidence": [], "confidence": 1.0}
    r = client.post("/internal/v1/preview", headers=TOKEN, json=_signed_preview(plan, s))
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "preview.sql_failed"
    assert "amount_incl_tax" in r.json()["error"]["message"]


def test_validate_endpoint(client):  # noqa: F811
    r = client.post("/internal/v1/model/validate", headers=TOKEN, json={"snapshot": _snap(), "explain": False})
    assert r.status_code == 200 and r.json()["ok"]
