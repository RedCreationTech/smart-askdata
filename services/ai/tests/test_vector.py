"""向量召回: 索引 (内存 / pgvector) 与规划器的使用方式。

规划逻辑用脚本化的 FakeIndex 测试 (确定性); 真实模型的效果用 fixtures/recall.yaml 验收 (本地没有模型时跳过)。
"""
import datetime as dt
import json
import os

import numpy as np
import pytest
import yaml

from askdata.eval.plan_check import check_plan
from askdata.planner.graph import Planner
from askdata.planner.link import Linker
from askdata.planner.rules import RulePlanner
from askdata.vector.index import Doc, Hit, MemoryIndex, docs_for
from conftest import AS_OF, ROOT


class CharEmbedder:
    """按汉字做词袋的假向量: 共同汉字越多越相似。只用来测索引机制, 不代表真实效果。"""
    model_name = "test-char-bag"
    dim = 256

    def __init__(self):
        self.calls = 0

    def encode(self, texts):
        self.calls += len(texts)
        m = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            for ch in t:
                m[i, ord(ch) % self.dim] += 1.0
        n = np.linalg.norm(m, axis=1, keepdims=True)
        n[n == 0] = 1
        return m / n


class FakeIndex:
    """脚本化检索结果: {(文本, kind): [Hit...]}"""
    backend = "fake"

    def __init__(self, table):
        self.table = table

    def search(self, text, kinds=("metric",), k=5, ref=None):
        out = []
        for kind in kinds:
            out += self.table.get((text, kind), [])
        return sorted(out, key=lambda h: -h.score)[:k]


@pytest.fixture(scope="module")
def vi():
    return json.loads((ROOT / "services/ai/tests/fixtures/value_index.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 索引
def test_docs_cover_labels_synonyms_and_values(model, vi):
    docs = docs_for(model, vi)
    assert Doc("metric", "metric.sales_revenue", "销售收入") in docs
    assert Doc("metric", "metric.sales_revenue", "营收", "synonym") in docs
    assert Doc("value", "dim.region", "华东大区", "value", ("华东大区",)) in docs
    assert Doc("value", "dim.batch_status", "拒收", "value_label", ("rejected",)) in docs
    assert any(d.source == "value_alias" and d.values == ("感冒类",) for d in docs)
    assert len(docs) == len(set(docs))


def test_memory_index_keeps_best_doc_per_object(model, vi):
    ix = MemoryIndex(docs_for(model, vi), CharEmbedder())
    hits = ix.search("销售收入", ["metric"], 5)
    assert hits[0].ref == "metric.sales_revenue" and hits[0].score == pytest.approx(1.0, abs=1e-5)
    assert len({h.ref for h in hits}) == len(hits), "同一指标只出现一次"
    assert all(h.kind == "value" and h.ref == "dim.region" for h in ix.search("华东", ["value"], 3, ref="dim.region"))


@pytest.fixture(scope="module")
def pg_dsn():
    dsn = os.environ.get("ASKDATA_TEST_META_DSN", "host=localhost dbname=askdata_test user=askdata password=askdata")
    from askdata.vector.index import pgvector_available
    if not pgvector_available(dsn):
        pytest.skip("测试库未安装 pgvector")
    return dsn


def test_pgvector_index_roundtrip_and_cache(model, vi, pg_dsn):
    from askdata.vector.index import PgVectorIndex
    emb = CharEmbedder()
    docs = docs_for(model, vi)
    ix = PgVectorIndex(pg_dsn, 900001, docs, emb)
    hits = ix.search("退货金额", ["metric"], 3)
    assert hits[0].ref == "metric.return_amount" and hits[0].score == pytest.approx(1.0, abs=1e-4)
    v = ix.search("华东大区", ["value"], 1)[0]
    assert v.values == ("华东大区",) and v.source == "value"
    # 另一个版本复用同样的文本: 不需要重新计算向量, 且检索结果互不串版本
    emb2 = CharEmbedder()
    PgVectorIndex(pg_dsn, 900002, docs[:10], emb2)
    assert emb2.calls == 0, "文本相同的向量从缓存读取"
    assert all(h.ref for h in PgVectorIndex(pg_dsn, 900002, docs[:10], emb2).search("营收", ["metric"], 50))
    other = PgVectorIndex(pg_dsn, 900002, docs[:10], emb2).search("华东大区", ["value"], 5)
    assert all(h.values != ("华东大区",) for h in other), "版本 900002 只有前 10 个文档"


# ---------------------------------------------------------------- 规划器如何使用召回结果
def _rules(model, table):
    linker = Linker(model, {})
    return RulePlanner(model, linker, FakeIndex(table))


def test_residual_segments_drop_linked_and_filler(model):
    r = _rules(model, {})
    q = "今年哪个产品卖得最好"
    assert r.residual_segments(q, r.linker.link(q)) == ["卖得"]
    q = "上个月广东省的销售收入"
    assert r.residual_segments(q, r.linker.link(q)) == ["广东省"]


def test_missing_metric_offers_ranked_candidates(model):
    r = _rules(model, {("营业额", "metric"): [Hit("metric", "metric.sales_revenue", "销售收入", 0.76),
                                             Hit("metric", "metric.sales_qty", "销售数量", 0.63)]})
    p = r.plan("今年的营业额", AS_OF, 1)
    c = p["clarify"]
    assert p["intent"] == "clarify" and c["reason"] == "missing_metric"
    assert [o["label"] for o in c["options"]] == ["销售收入"], "0.63 低于候选阈值, 不作为选项"
    assert c["options"][0]["patch"]["metrics"] == [{"ref": "metric.sales_revenue"}]
    assert any(e["via"] == "vector" and e["target"] == "metric.sales_revenue" for e in p["evidence"])


def test_unrelated_metric_is_rejected_with_suggestions(model):
    r = _rules(model, {("市场份额", "metric"): [Hit("metric", "metric.sales_revenue", "销售收入", 0.70)]})
    p = r.plan("我们的市场份额", AS_OF, 1)
    assert p["intent"] == "reject" and p["reject"]["reason"] == "undefined_metric"
    assert p["reject"]["suggestions"] == ["销售收入"]


def test_similar_value_is_used_as_filter_and_disclosed(model):
    r = _rules(model, {("广东省", "value"): [Hit("value", "dim.province", "广东", 0.895, "value", ("广东",)),
                                            Hit("value", "dim.city", "广州", 0.774, "value", ("广州",))]})
    p = r.plan("上个月广东省的销售收入", AS_OF, 1)
    assert p["intent"] == "metric_query"
    assert {"ref": "dim.province", "op": "in", "values": ["广东"]} in p["filters"]
    assert any("广东省" in a["text"] and a["field"] == "filters" for a in p["assumptions"])
    assert p["confidence"] <= 0.75


def test_moderately_similar_values_become_choices(model):
    r = _rules(model, {("感冒灵", "value"): [Hit("value", "dim.product_category", "感冒药", 0.807, "value_alias", ("感冒类",)),
                                            Hit("value", "dim.product_name", "康宁感冒灵颗粒", 0.78, "value", ("康宁感冒灵颗粒",))]})
    p = r.plan("今年感冒灵的销量", AS_OF, 1)
    c = p["clarify"]
    assert p["intent"] == "clarify" and c["reason"] == "missing_value"
    assert [o["label"] for o in c["options"]] == ["产品线：感冒类", "产品：康宁感冒灵颗粒"]
    assert c["options"][1]["patch"]["filters"] == [{"ref": "dim.product_name", "op": "in", "values": ["康宁感冒灵颗粒"]}]
    assert c["partial_plan"]["metrics"] == [{"ref": "metric.sales_qty"}]


def test_value_without_literal_overlap_is_ignored(model):
    r = _rules(model, {("卖得", "value"): [Hit("value", "dim.batch_status", "拒收", 0.95, "value_label", ("rejected",))]})
    p = r.plan("今年哪个产品卖得最好的销售收入", AS_OF, 1)
    assert p["intent"] == "metric_query" and not p["filters"]


def test_qualifier_clarify_ranks_vector_candidates_first(model):
    r = _rules(model, {("含税收入", "metric"): [Hit("metric", "metric.sales_revenue", "收入", 0.77)]})
    p = r.plan("上季度各大区含税收入", AS_OF, 1)
    assert p["clarify"]["reason"] == "low_confidence"
    assert p["clarify"]["options"][0]["label"] == "销售收入"


# ---------------------------------------------------------------- 真实模型效果 (需要本地向量模型)
@pytest.fixture(scope="module")
def real_index(model, vi):
    from askdata.vector.embed import from_env
    from askdata.vector.index import build_index
    emb = from_env()
    if emb is None:
        pytest.skip("本地向量模型不可用 (ASKDATA_EMBED=off 或未下载)")
    return build_index(model, vi, emb, mode="memory")


def test_recall_set_with_real_model(model, vi, real_index):
    spec = yaml.safe_load((ROOT / "services/ai/tests/fixtures/recall.yaml").read_text(encoding="utf-8"))
    planner = Planner(model, vi, vectors=real_index)
    as_of = dt.date.fromisoformat(spec["as_of"])
    fails = {c["q"]: check_plan(c["expect"], planner.run(c["q"], as_of)["plan"], as_of) for c in spec["cases"]}
    assert {q: f for q, f in fails.items() if f} == {}


def test_acceptance_unchanged_with_vectors(model, vi, real_index, acceptance):
    """向量召回不能让任何标准问题退步。"""
    planner = Planner(model, vi, vectors=real_index)
    for code, c in acceptance.items():
        exp = c["expect"]
        if exp.get("reject", {}).get("reason") == "policy_denied":
            exp = {"intent": "metric_query"}
        hist = [{"question": h, "plan": planner.run(h, AS_OF)["plan"]} for h in c.get("history", [])]
        assert check_plan(exp, planner.run(c["question"], AS_OF, hist)["plan"], AS_OF) == [], code


def test_short_question_with_new_metric_is_not_a_followup(model):
    r = _rules(model, {("营业额", "metric"): [Hit("metric", "metric.sales_revenue", "销售收入", 0.76)]})
    prev = r.plan("上个月广东的销售收入", AS_OF, 1)
    p = r.plan("今年的营业额", AS_OF, 1, history=[{"question": "上个月广东的销售收入", "plan": prev}])
    assert p["intent"] == "clarify" and p["clarify"]["reason"] == "missing_metric"
    followup = r.plan("那华南呢", AS_OF, 1, history=[{"question": "上个月广东的销售收入", "plan": prev}])
    assert followup["intent"] == "metric_query", "真正的追问不受影响"


# ---------------------------------------------------------------- 大模型不能静默替换 (planner/graph.py ground)
def _plan(ref, filters=()):
    return {"version": "1.0", "intent": "metric_query", "question": "x", "release_id": 1, "metrics": [{"ref": ref}],
            "dimensions": [], "time": {"dimension": None, "range": {"type": "to_date", "unit": "year"}, "grain": None},
            "filters": list(filters), "compare": [], "having": [], "order_by": [], "limit": 100, "detail": None,
            "clarify": None, "reject": None, "assumptions": [], "evidence": [], "confidence": 0.9}


def _hybrid(model, vi, table, responses):
    from askdata.planner.graph import Planner
    from askdata.planner.llm import Scripted
    return Planner(model, vi, llm=Scripted(responses), mode="hybrid", vectors=FakeIndex(table))


def test_llm_pick_for_unknown_metric_becomes_recommended_option(model, vi):
    p = _hybrid(model, vi, {("今年订单量", "metric"): [Hit("metric", "metric.order_count", "订单数", 0.82)]},
                [_plan("metric.order_count")])
    out = p.run("今年订单量", AS_OF)
    c = out["plan"]["clarify"]
    assert out["source"] == "llm+ground" and out["plan"]["intent"] == "clarify" and c["reason"] == "missing_metric"
    assert c["options"][0]["label"] == "订单数" and c["options"][0]["description"].startswith("推荐")
    assert c["options"][0]["patch"]["metrics"] == [{"ref": "metric.order_count"}]
    assert len(c["options"]) == 1, "与推荐项相同的候选去重"


def test_llm_clarify_keeps_rule_reason_and_metric_labels(model, vi):
    llm_clarify = {**_plan("metric.sales_revenue"), "intent": "clarify", "metrics": [],
                   "clarify": {"reason": "ambiguous_term", "question": "“营业额”指哪个口径?",
                               "options": [{"label": "销售数量（盒）", "patch": {"metrics": [{"ref": "metric.sales_qty"}]}},
                                           {"label": "销售收入（不含税）", "patch": {"metrics": [{"ref": "metric.sales_revenue"}]}}]}}
    p = _hybrid(model, vi, {("营业额", "metric"): [Hit("metric", "metric.sales_revenue", "销售收入", 0.76)]}, [llm_clarify])
    c = p.run("今年的营业额", AS_OF)["plan"]["clarify"]
    assert c["reason"] == "missing_metric" and c["question"] == "“营业额”指哪个口径?"
    assert [o["label"] for o in c["options"]] == ["销售数量", "销售收入"]
    assert all({"metrics", "dimensions", "filters"} <= set(o["patch"]) for o in c["options"]), "选项 patch 完整, 选了就能执行"


VALUE_HITS = {("感冒灵", "value"): [Hit("value", "dim.product_category", "感冒药", 0.807, "value_alias", ("感冒类",)),
                                  Hit("value", "dim.product_name", "康宁感冒灵颗粒", 0.78, "value", ("康宁感冒灵颗粒",))]}


def test_llm_value_containing_the_words_is_used_and_disclosed(model, vi):
    f = {"ref": "dim.product_name", "op": "in", "values": ["康宁感冒灵颗粒"]}
    out = _hybrid(model, vi, VALUE_HITS, [_plan("metric.sales_qty", [f])]).run("今年感冒灵的销量", AS_OF)
    assert out["source"] == "llm" and out["plan"]["intent"] == "metric_query" and out["plan"]["filters"] == [f]
    assert any(a["field"] == "filters" and "康宁感冒灵颗粒" in a["text"] for a in out["plan"]["assumptions"])


def test_llm_value_without_literal_overlap_is_only_a_suggestion(model, vi):
    f = {"ref": "dim.product_category", "op": "in", "values": ["感冒类"]}
    out = _hybrid(model, vi, VALUE_HITS, [_plan("metric.sales_qty", [f])]).run("今年感冒灵的销量", AS_OF)
    c = out["plan"]["clarify"]
    assert out["plan"]["intent"] == "clarify" and c["reason"] == "missing_value"
    assert [o["label"] for o in c["options"]][:2] == ["产品线：感冒类", "产品：康宁感冒灵颗粒"]
    assert c["options"][0]["description"].startswith("推荐")


def test_phrase_for_whole_question_hits():
    """整句触发的候选, 证据里的说法去掉时间与虚词 (用于同义词建议: “订单量” 而不是 “今年订单量”)。"""
    from askdata.planner import timeparse
    from askdata.planner.rules import RulePlanner
    ph = lambda q: RulePlanner.phrase(q, timeparse.parse(q, AS_OF))  # noqa: E731
    assert ph("今年订单量") == "订单量"
    assert ph("上个月的回款情况") == "回款"
    assert ph("今年的营业额是多少") == "营业额"
