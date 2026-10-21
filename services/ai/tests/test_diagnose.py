"""链接诊断 (06 §3.4 “测试链接”): 词典命中、时间、没命中的片段与近邻、规则草稿; 工作区快照里的新同义词立即生效。"""
import copy
import datetime as dt
import json

import pytest

from askdata.planner import diagnose
from askdata.planner.graph import Planner
from askdata.vector.index import Hit
from conftest import ROOT

AS_OF = dt.date(2026, 9, 23)


@pytest.fixture(scope="module")
def vi():
    return json.loads((ROOT / "services/ai/tests/fixtures/value_index.json").read_text(encoding="utf-8"))


class FakeIndex:
    backend = "fake"

    def __init__(self, table):
        self.table = table

    def search(self, text, kinds=("metric",), k=5, ref=None):
        return [h for kind in kinds for h in self.table.get((text, kind), [])][:k]


def _report(base, q, snapshot=None):
    model, linker, rules = diagnose.for_snapshot(base, snapshot)
    return diagnose.link_report(model, linker, rules, base.vectors, q, AS_OF)


def test_links_time_and_draft(model, vi):
    r = _report(Planner(model, vi), "上个月华东大区各产品线销售收入")
    by_span = {l["span"]: l["targets"] for l in r["links"]}
    assert by_span["销售收入"][0] == {"kind": "metric", "ref": "metric.sales_revenue", "via": "exact",
                                    "via_label": "名称", "label": "销售收入"}
    assert any(t["kind"] == "value" and t["values"] == ["华东大区"] for t in by_span["华东大区"])
    assert r["time"]["range"] == {"type": "relative", "unit": "month", "offset": -1, "count": 1}
    assert r["draft"]["intent"] == "metric_query" and r["draft"]["metrics"][0]["label"] == "销售收入"
    assert r["residual"] == []


def test_unknown_word_shows_neighbours_and_workspace_synonym_fixes_it(model, vi):
    base = Planner(model, vi, vectors=FakeIndex({("营业额", "metric"): [Hit("metric", "metric.sales_revenue", "销售额", 0.76)]}))
    before = _report(base, "今年的营业额")
    assert before["residual"][0]["text"] == "营业额"
    assert before["residual"][0]["candidates"][0] == {"kind": "metric", "ref": "metric.sales_revenue", "label": "销售收入",
                                                      "text": "销售额", "score": 0.76, "source": "label"}
    assert before["draft"]["clarify"]["reason"] == "missing_metric"

    snap = copy.deepcopy(model.snapshot)
    snap["terms"].append({"text": "营业额", "kind": "synonym", "target": "metric.sales_revenue"})
    after = _report(base, "今年的营业额", snap)
    assert after["links"][0]["span"] == "营业额" and after["links"][0]["targets"][0]["via_label"] == "同义词"
    assert after["residual"] == [] and after["draft"]["intent"] == "metric_query"


def test_ambiguous_term_lists_options(model, vi):
    r = _report(Planner(model, vi), "今年的业绩")
    amb = [t for l in r["links"] for t in l["targets"] if t["kind"] == "ambiguous"]
    assert amb and len(amb[0]["options"]) >= 2
    assert r["draft"]["clarify"]["reason"] == "ambiguous_term"


def test_endpoint_uses_workspace_snapshot(model, vi, monkeypatch):
    from fastapi.testclient import TestClient
    from askdata import app as appmod

    class Store:
        def planner(self, release_id):
            return Planner(model, vi)
    monkeypatch.setattr(appmod, "get_store", lambda: Store())
    monkeypatch.setenv("AI_PLANE_TOKEN", "t0k3n")
    c = TestClient(appmod.app)
    snap = copy.deepcopy(model.snapshot)
    snap["terms"].append({"text": "营业额", "kind": "synonym", "target": "metric.sales_revenue"})
    r = c.post("/internal/v1/link", headers={"Authorization": "Bearer t0k3n"},
               json={"question": "今年的营业额", "release_id": 1, "snapshot": snap, "today": "2026-09-23"})
    assert r.status_code == 200 and r.json()["draft"]["metrics"][0]["ref"] == "metric.sales_revenue"
    bad = copy.deepcopy(model.snapshot)
    bad["dimensions"].append({"ref": "dim.x", "label": "x", "dataset": "ds.nope", "expr": "x", "type": "categorical"})
    assert c.post("/internal/v1/link", headers={"Authorization": "Bearer t0k3n"},
                  json={"question": "x", "release_id": 1, "snapshot": bad}).status_code == 422
