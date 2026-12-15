"""规划链测试: 规则模式跑验收问题; 用 Scripted 模型测试 混合/重试/兜底 逻辑 (不依赖真实大模型)。"""
import copy
import json

import pytest
import yaml

from askdata.eval.plan_check import check_plan
from askdata.planner import context as ctxmod
from askdata.planner.graph import Planner
from askdata.planner.llm import LLMError, Scripted
from askdata.semantic.model import SemanticModel
from conftest import AS_OF, ROOT

VALUE_INDEX = ROOT / "services/ai/tests/fixtures/value_index.json"


@pytest.fixture(scope="module")
def vi():
    return json.loads(VALUE_INDEX.read_text(encoding="utf-8"))


def _cases():
    spec = yaml.safe_load((ROOT / "demo/acceptance.yaml").read_text(encoding="utf-8"))
    return spec["cases"] + spec["guards"]


@pytest.mark.parametrize("case", _cases(), ids=lambda c: c["code"])
def test_rule_planner_acceptance(case, model, vi):
    p = Planner(model, vi, llm=None)
    history = []
    for h in case.get("history", []):
        history.append({"question": h, "plan": p.run(h, AS_OF)["plan"]})
    out = p.run(case["question"], AS_OF, history)
    exp = case["expect"]
    if exp.get("reject", {}).get("reason") == "policy_denied":
        # 权限拒绝由 Core 审批完成, 规划层应给出正常计划
        assert out["plan"]["intent"] == "metric_query" and not out["errors"]
        return
    assert not out["errors"], out["errors"]
    fails = check_plan(exp, out["plan"], AS_OF)
    assert not fails, fails
    for kw in exp.get("normalized_question_includes", []):
        assert kw in out["normalized_question"]


def _good_plan(ref="metric.sales_revenue"):
    return {"version": "1.0", "intent": "metric_query", "question": "x", "release_id": 1,
            "metrics": [{"ref": ref}], "dimensions": [], "time": {"dimension": None, "range": {"type": "to_date", "unit": "year"}, "grain": None},
            "filters": [], "compare": [], "having": [], "order_by": [], "limit": 100, "detail": None, "clarify": None,
            "reject": None, "assumptions": [], "evidence": [], "confidence": 0.9}


def test_hybrid_uses_llm_when_rules_find_no_metric(model, vi):
    """规则找不到指标时调用模型; 模型的理解没有词典依据, 以单选项澄清请用户确认 (选了就按它执行)。"""
    llm = Scripted([_good_plan("metric.gross_profit")])
    out = Planner(model, vi, llm=llm, mode="hybrid").run("今年赚了多少钱", AS_OF)
    c = out["plan"]["clarify"]
    assert out["source"] == "llm+ground" and c["reason"] == "missing_metric"
    assert [o["patch"]["metrics"] for o in c["options"]] == [[{"ref": "metric.gross_profit"}]]
    assert c["partial_plan"]["intent"] == "metric_query" and c["partial_plan"]["time"]
    assert len(out["llm_calls"]) == 1 and out["llm_calls"][0]["prompt_version"] == ctxmod.PROMPT_VERSION


def test_llm_metric_with_dictionary_evidence_is_used_directly(model, vi):
    llm = Scripted([{**_good_plan("metric.deviation_count"), "dimensions": [{"ref": "dim.deviation_category"}]}])
    out = Planner(model, vi, llm=llm, mode="hybrid").run("今年各类偏差数量", AS_OF)
    assert out["source"] == "llm" and out["plan"]["intent"] == "metric_query"


def test_hybrid_skips_llm_when_rules_confident(model, vi):
    llm = Scripted([])
    out = Planner(model, vi, llm=llm, mode="hybrid").run("上个月各大区销售收入", AS_OF)
    assert out["source"] == "rule" and llm.prompts == []


def test_singular_superlative_defaults_to_top1(model, vi):
    p = Planner(model, vi, llm=None)
    top1 = p.run("今年销售收入最高的产品", AS_OF)["plan"]
    assert top1["order_by"] == [{"ref": "metric.sales_revenue", "dir": "desc"}] and top1["limit"] == 1
    monthly = p.run("今年每个月销售收入最高的产品", AS_OF)["plan"]
    assert monthly["limit"] == 100


def test_build_value_index_quotes_reserved_table_names(model):
    from askdata.planner.link import build_value_index

    class Cur:
        def __init__(self, owner): self.owner = owner
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def execute(self, sql): self.owner.sql = sql
        def fetchall(self): return [("消化类",)]

    class Conn:
        def __init__(self, owner): self.owner = owner
        def cursor(self): return Cur(self.owner)
        def close(self): pass

    class Conns:
        def __init__(self): self.sql = ""
        def connect(self, code, timeout): return Conn(self)

    m = copy.deepcopy(model.snapshot)
    for d in m["dimensions"]:
        d["value_index"] = d["ref"] == "dim.product_category"
    c = Conns()
    vi = build_value_index(SemanticModel(m), c)
    assert vi == {"dim.product_category": ["消化类"]}
    assert '"category_name"' in c.sql and '"v"' in c.sql


def test_delegated_award_query_executes_without_reconfirm():
    zj = SemanticModel(json.loads((ROOT / "demo/zhongji/semantic_model.json").read_text(encoding="utf-8")))
    award = {**_good_plan("metric.zj_first_pass_rate"),
             "metrics": [{"ref": "metric.zj_first_pass_rate"}, {"ref": "metric.zj_work_hours"},
                         {"ref": "metric.zj_overtime_hours"}, {"ref": "metric.zj_task_count"}],
             "dimensions": [{"ref": "dim.zj_lab_name"}, {"ref": "dim.zj_staff_name"}],
             "time": {"dimension": None, "range": {"type": "to_date", "unit": "year"}, "grain": None},
             "order_by": [{"ref": "metric.zj_work_hours", "dir": "desc"}], "limit": 10}
    out = Planner(zj, {}, llm=Scripted([award]), mode="hybrid").run(
        "我想表彰一些实验室的工作人员，你自己让 AI 定个表彰维度", AS_OF)
    assert out["plan"]["intent"] == "metric_query" and not out["plan"]["clarify"]
    assert out["plan"]["limit"] == 10


def test_retry_with_validation_errors(model, vi):
    bad = _good_plan("metric.market_share")
    llm = Scripted([bad, _good_plan("metric.sales_revenue")])
    out = Planner(model, vi, llm=llm, mode="llm").run("今年卖了多少钱", AS_OF)
    assert out["attempts"] == 2 and not out["errors"]
    assert "plan.unknown_ref" in llm.prompts[1][1]           # 第二次提示带上了错误码


def test_fallback_to_clarify_after_retries(model, vi):
    llm = Scripted([_good_plan("metric.nope")] * 3)
    out = Planner(model, vi, llm=llm, mode="llm").run("今年的神秘指标", AS_OF)
    assert out["plan"]["intent"] == "clarify" and out["plan"]["clarify"]["reason"] == "low_confidence"
    assert out["attempts"] == 3


def test_llm_error_falls_back(model, vi):
    out = Planner(model, vi, llm=Scripted([LLMError("timeout")]), mode="llm").run("今年卖了多少钱", AS_OF)
    assert out["plan"]["intent"] == "clarify"


def test_rule_time_overrides_llm(model, vi):
    wrong_time = _good_plan()
    wrong_time["time"]["range"] = {"type": "relative", "unit": "month", "offset": 0, "count": 1}
    out = Planner(model, vi, llm=Scripted([wrong_time]), mode="llm").run("上季度销售收入", AS_OF)
    assert out["plan"]["time"]["range"] == {"type": "relative", "unit": "quarter", "offset": -1, "count": 1}


def test_write_intent_never_reaches_llm(model, vi):
    llm = Scripted([_good_plan()])
    out = Planner(model, vi, llm=llm, mode="llm").run("删除上个月的退货单", AS_OF)
    assert out["plan"]["reject"]["reason"] == "write_operation" and llm.prompts == []


def test_context_pack_only_contains_model_refs(model, vi):
    llm = Scripted([_good_plan()])
    Planner(model, vi, llm=llm, mode="llm").run("上个月华东大区销售收入", AS_OF)
    user = llm.prompts[0][1]
    assert "metric.sales_revenue" in user and "sales_order_line" not in user   # 模型看不到物理表名


def test_openai_compatible_client_wire_format(monkeypatch):
    """DeepSeek / 通义等 OpenAI 兼容接口: 请求体与响应解析。"""
    import httpx
    from askdata.planner.llm import OpenAICompatible
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen.update(url=url, body=json, headers=headers)
        return httpx.Response(200, json={"choices": [{"message": {"content": "```json\n{\"intent\": \"reject\"}\n```"}}],
                                         "usage": {"prompt_tokens": 12, "completion_tokens": 3}})
    monkeypatch.setattr(httpx, "post", fake_post)
    obj, usage = OpenAICompatible("https://api.deepseek.com/v1/", "sk-test", "deepseek-chat").complete_json("系统 JSON", "问题")
    assert seen["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert seen["body"]["model"] == "deepseek-chat" and seen["body"]["temperature"] == 0
    assert seen["body"]["response_format"] == {"type": "json_object"}
    assert seen["headers"]["Authorization"] == "Bearer sk-test"
    assert obj == {"intent": "reject"} and usage == {"in_tokens": 12, "out_tokens": 3}


def test_breakdown_without_dimension_goes_to_llm(model, vi):
    llm = Scripted([{**_good_plan("metric.deviation_count"), "dimensions": [{"ref": "dim.deviation_category"}]}])
    out = Planner(model, vi, llm=llm, mode="hybrid").run("今年各类偏差数量", AS_OF)
    assert out["source"] == "llm" and out["plan"]["dimensions"] == [{"ref": "dim.deviation_category"}]


@pytest.mark.parametrize("q,word", [("上季度各大区净收入", "净收入"), ("今年销售收入增长率", "销售收入增长"),
                                    ("上个月各大区含税收入", "含税收入")])
def test_metric_name_with_unknown_qualifier_asks_instead_of_guessing(model, vi, q, word):
    """“净收入”不能被静默当成“销售收入”: 规则模式下改为确认式澄清。"""
    out = Planner(model, vi, llm=None).run(q, AS_OF)
    c = out["plan"]["clarify"]
    assert out["plan"]["intent"] == "clarify" and c["reason"] == "low_confidence" and word in c["question"]
    assert c["options"][0]["patch"]["metrics"] == [{"ref": "metric.sales_revenue"}]
    assert c["partial_plan"]["dimensions"] or c["partial_plan"]["time"]


def test_qualifier_check_goes_to_llm_in_hybrid(model, vi):
    """“净收入”词典里没有: 模型的理解 (毛利) 作为推荐选项, 不直接替用户选定口径。"""
    llm = Scripted([_good_plan("metric.gross_profit")])
    out = Planner(model, vi, llm=llm, mode="hybrid").run("今年净收入多少", AS_OF)
    c = out["plan"]["clarify"]
    assert out["source"] == "llm+ground" and len(llm.prompts) == 1
    assert out["plan"]["intent"] == "clarify" and c["reason"] == "low_confidence"
    assert c["options"][0]["patch"]["metrics"] == [{"ref": "metric.gross_profit"}]
    assert c["options"][0]["description"].startswith("推荐")
    assert any(o["patch"]["metrics"] == [{"ref": "metric.sales_revenue"}] for o in c["options"][1:])
