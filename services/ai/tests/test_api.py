"""AI Plane HTTP 接口: 服务令牌、计划签名校验、执行链路。"""
import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from conftest import DEFAULT_DS, ROOT

TOKEN = {"Authorization": "Bearer t0k3n"}
KEY = "unit-test-signing-key-1234"


@pytest.fixture(scope="module")
def client(conns):
    import os
    from askdata import app as appmod
    os.environ.update({"AI_PLANE_TOKEN": "t0k3n", "PLAN_SIGNING_KEY": KEY,
                       "ASKDATA_RELEASE_FILE": str(ROOT / "demo/semantic_model.json"),
                       "ASKDATA_DATASOURCES": json.dumps(DEFAULT_DS)})
    os.environ.pop("ASKDATA_META_DSN", None)
    os.environ.pop("ASKDATA_LLM_PROVIDER", None)
    appmod.store = None
    return TestClient(appmod.app)


def _signed(plan, injected=(), masks=()):
    payload = json.dumps({"plan": plan, "approved": {"run_id": "r1", "as_of": "2026-09-23", "user_id": 1, "release_id": 1,
                                                     "injected_filters": list(injected), "column_masks": list(masks),
                                                     "datasource_ids": [], "plan_hash": "x"}},
                         ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {"payload": payload, "signature": "hmac-sha256:" + hmac.new(KEY.encode(), payload.encode(), hashlib.sha256).hexdigest()}


def test_token_required(client):
    assert client.post("/internal/v1/plan", json={"release_id": 1, "question": "x"}).status_code == 401


def test_plan_endpoint(client):
    r = client.post("/internal/v1/plan", headers=TOKEN,
                    json={"release_id": 1, "question": "上个月各大区销售收入", "today": "2026-09-23"})
    assert r.status_code == 200
    body = r.json()
    assert body["plan"]["metrics"] == [{"ref": "metric.sales_revenue"}] and body["source"] == "rule"


def test_execute_rejects_bad_signature(client, plans):
    s = _signed(plans["Q01"])
    s["signature"] = s["signature"][:-2] + "00"
    r = client.post("/internal/v1/execute", headers=TOKEN, json=s)
    assert r.status_code == 400 and r.json()["error"]["code"] == "signature_invalid"


def test_execute_rejects_tampered_payload(client, plans):
    s = _signed(plans["N03"], [{"ref": "dim.region", "op": "in", "values": ["华东大区"]}])
    s["payload"] = s["payload"].replace("华东大区", "华北大区")
    assert client.post("/internal/v1/execute", headers=TOKEN, json=s).status_code == 400


def test_execute_with_injection(client, plans):
    r = client.post("/internal/v1/execute", headers=TOKEN,
                    json=_signed(plans["N03"], [{"ref": "dim.region", "op": "in", "values": ["华东大区"]}]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert [row[0] for row in body["rows"]] == ["华东大区"]
    assert body["sql"].count("region.region_name IN") == 1


def test_execute_masks_columns(client, plans):
    """审批给出的 column_masks: 对应维度列在返回前脱敏, 指标列不动。"""
    plain = client.post("/internal/v1/execute", headers=TOKEN, json=_signed(plans["Q08"])).json()
    r = client.post("/internal/v1/execute", headers=TOKEN,
                    json=_signed(plans["Q08"], masks=[{"ref": "dim.customer_name", "mode": "mask"}]))
    assert r.status_code == 200, r.text
    body = r.json()
    i = next(i for i, c in enumerate(body["columns"]) if c["ref"] == "dim.customer_name")
    assert body["columns"][i]["masked"] is True
    assert all("*" in row[i] and row[i] != p[i] for row, p in zip(body["rows"], plain["rows"]))
    assert [row[:i] + row[i + 1:] for row in body["rows"]] == [row[:i] + row[i + 1:] for row in plain["rows"]]


def test_execute_rejects_invalid_plan(client, plans):
    bad = {**plans["Q07"], "dimensions": [{"ref": "dim.customer_name"}]}
    r = client.post("/internal/v1/execute", headers=TOKEN, json=_signed(bad))
    assert r.status_code == 422 and r.json()["error"]["code"] == "plan.dimension_not_allowed"


def test_narrate_endpoint(client, plans):
    ex = client.post("/internal/v1/execute", headers=TOKEN, json=_signed(plans["Q01"])).json()
    r = client.post("/internal/v1/narrate", headers=TOKEN,
                    json={"release_id": 1, "question": "q", "plan": plans["Q01"], "result": ex})
    assert r.status_code == 200 and "891.2 万元" in r.json()["text"]
