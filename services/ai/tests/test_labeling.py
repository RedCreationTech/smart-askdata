"""中文名称建议 (askdata.labeling, /internal/v1/labels/suggest)。"""
import json
import os

import pytest
from fastapi.testclient import TestClient

from askdata import labeling
from askdata.planner import llm as llm_mod
from conftest import ROOT


class FakeLLM:
    """按收到的 items 回答: names 里有的给名称, 没有的给 null; fail_refs 里的 ref 所在批次抛错。"""
    model = "fake"

    def __init__(self, names, fail_refs=()):
        self.names, self.fail_refs, self.batches, self.payloads = names, set(fail_refs), [], []

    def complete_json(self, system, user, *, max_tokens=2000):
        self.payloads.append(json.loads(user))
        items = json.loads(user)["items"]
        self.batches.append([it["ref"] for it in items])
        if self.fail_refs & {it["ref"] for it in items}:
            raise llm_mod.LLMError("boom")
        return {"labels": [{"ref": it["ref"], "label": self.names.get(it["name"])} for it in items]
                + [{"ref": "ds.not_asked", "label": "不该出现"}]}, {"in_tokens": 1, "out_tokens": 1}


def test_clean_label():
    assert labeling.clean_label(" “客户信息表” ") == "客户信息"
    assert labeling.clean_label("订单状态字段") == "订单状态"
    assert labeling.clean_label("销售代表") == "销售代表"            # 不能把 “代表” 的 “表” 去掉
    assert labeling.clean_label("报表") == "报表"
    assert labeling.clean_label("客户") == "客户"
    assert labeling.clean_label("SKU 编号") == "SKU 编号"
    assert labeling.clean_label("order status") is None           # 没有汉字
    assert labeling.clean_label("这是一个非常非常非常非常长的名称啊") is None
    assert labeling.clean_label(None) is None


def test_suggest_keeps_order_and_drops_unknown():
    items = [{"ref": "ds.sales_order", "kind": "dataset", "name": "sales_order"},
             {"ref": "dim.status", "kind": "dimension", "name": "status", "table": "sales_order",
              "samples": ["paid", "shipped", "x" * 80]},
             {"ref": "dim.flag_x", "kind": "dimension", "name": "flag_x", "table": "sales_order"}]
    fake = FakeLLM({"sales_order": "销售订单", "status": "订单状态"})
    labels, calls = labeling.suggest(fake, items)
    assert labels == [{"ref": "ds.sales_order", "label": "销售订单"}, {"ref": "dim.status", "label": "订单状态"},
                      {"ref": "dim.flag_x", "label": None}]
    assert len(calls) == 1 and calls[0]["node"] == "labels"


def test_prompt_carries_context_and_truncates_samples():
    fake = FakeLLM({})
    labeling.suggest(fake, [{"ref": "dim.status", "kind": "dimension", "name": "status", "table": "sales_order",
                             "comment": None, "samples": ["a" * 80, "b", "c", "d", "e", "f"]}])
    it = fake.payloads[0]["items"][0]
    assert it["table"] == "sales_order" and "comment" not in it
    assert it["samples"] == ["a" * 30, "b", "c", "d", "e"]


def test_batches_run_in_parallel_and_a_failed_batch_only_loses_its_items():
    items = [{"ref": f"dim.c{i}", "kind": "dimension", "name": f"c{i}", "table": "t"} for i in range(95)]
    fake = FakeLLM({f"c{i}": f"字段{i}" for i in range(95)}, fail_refs={"dim.c50"})
    labels, calls = labeling.suggest(fake, items)
    assert sorted(len(b) for b in fake.batches) == [15, 40, 40]
    assert len(calls) == 2
    got = {x["ref"]: x["label"] for x in labels}
    assert got["dim.c0"] == "字段0" and got["dim.c94"] == "字段94"
    assert all(got[f"dim.c{i}"] is None for i in range(40, 80))      # 第二批失败
    assert [x["ref"] for x in labels] == [it["ref"] for it in items]


@pytest.fixture()
def client():
    from askdata import app as appmod
    os.environ.update({"AI_PLANE_TOKEN": "t0k3n", "ASKDATA_RELEASE_FILE": str(ROOT / "demo/semantic_model.json")})
    os.environ.pop("ASKDATA_META_DSN", None)
    os.environ.pop("ASKDATA_LLM_PROVIDER", None)
    appmod.store = None
    yield TestClient(appmod.app), appmod
    appmod.store = None


def test_endpoint_needs_llm(client):
    c, _ = client
    r = c.post("/internal/v1/labels/suggest", headers={"Authorization": "Bearer t0k3n"},
               json={"items": [{"ref": "ds.a", "kind": "dataset", "name": "a"}]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "llm.unavailable"


def test_endpoint_with_llm(client):
    c, appmod = client
    appmod.get_store().llm = FakeLLM({"sales_order": "销售订单"})
    r = c.post("/internal/v1/labels/suggest", headers={"Authorization": "Bearer t0k3n"},
               json={"items": [{"ref": "ds.sales_order", "kind": "dataset", "name": "sales_order"}]})
    assert r.status_code == 200
    assert r.json()["labels"] == [{"ref": "ds.sales_order", "label": "销售订单"}] and r.json()["model"] == "fake"
