"""知识库: 解析与切分 (askdata.kb.parse)、问法判断与关键词 (kb.text)、检索 (kb.index)、按资料回答 (kb.answer)、
口径建议提取 (kb.extract) 与接口。Demo 资料由 demo/kb/make_samples.py 生成 (不依赖写出的文件)。"""
import base64
import importlib.util
import io
import json
import os

import numpy as np
import pytest
import yaml
from fastapi.testclient import TestClient

from askdata.kb import answer as ka
from askdata.kb import extract as kx
from askdata.kb import parse as kp
from askdata.kb import text as kt
from askdata.kb.index import KbIndex
from askdata.planner import llm as llm_mod
from conftest import ROOT

_spec = importlib.util.spec_from_file_location("make_samples", ROOT / "demo/kb/make_samples.py")
samples_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(samples_mod)


@pytest.fixture(scope="module")
def samples() -> dict:
    return samples_mod.samples()


@pytest.fixture(scope="module")
def parsed(samples) -> dict:
    return {name: kp.parse(name, data) for name, data in samples.items()}


def contents(r) -> str:
    return "\n".join(c["content"] for c in r["chunks"])


# ============================================================================ 解析
def test_docx_headings_tables_and_locations(parsed):
    r = parsed[samples_mod.DOCX]
    locs = [c["metadata"]["location"] for c in r["chunks"]]
    assert "三、回款类指标 > 3.1 回款率" in locs
    assert not any(l.startswith("示例药业 销售指标口径手册") for l in locs), "文档标题不进位置路径"
    c = next(c for c in r["chunks"] if c["metadata"]["location"].endswith("3.1 回款率"))
    assert c["content"].startswith("3.1 回款率\n回款率 = 当期实际回款金额")
    table = next(c for c in r["chunks"] if c["metadata"]["location"] == "四、指标对照表")
    assert "指标：回款率；口径：实际回款金额 ÷ 应收账款金额；负责部门：财务部" in table["content"]
    assert all(c["content"] != c["metadata"]["location"].split(" > ")[-1] for c in r["chunks"]), "只有标题的片段被丢弃"
    assert [c["ordinal"] for c in r["chunks"]] == list(range(1, len(r["chunks"]) + 1))


def test_pdf_pages_headers_and_page_numbers(parsed):
    r = parsed[samples_mod.PDF]
    assert r["pages"] == 3 and len(r["chunks"]) == 3
    assert [c["metadata"]["page"] for c in r["chunks"]] == [1, 2, 3]
    text = contents(r)
    assert "内部制度" not in text, "每页重复的页眉被去掉"
    assert "- 1 -" not in text and "- 2 -" not in text, "页码被去掉"
    assert "住宿费每人每晚不超过 600 元" in text


def test_xlsx_rows_with_header_names(parsed):
    r = parsed[samples_mod.XLSX]
    assert r["sheets"] == 2
    first = r["chunks"][0]
    assert first["metadata"]["sheet"] == "客户分级" and first["metadata"]["rows"] == [2, 4]
    assert first["metadata"]["location"] == "工作表“客户分级” 第 2–4 行"
    assert "客户等级：A 级；年采购额 (万元)：500 及以上；折扣上限：8%；账期 (天)：90" in first["content"]


def test_pptx_slides_notes_and_tables(parsed):
    r = parsed[samples_mod.PPTX]
    by_slide = {c["metadata"]["slide"]: c for c in r["chunks"]}
    assert by_slide[4]["metadata"]["location"] == "第 4 张幻灯片「销售代表考核口径」"
    assert "备注：目标达成率 = 销售收入 ÷ 销售目标" in by_slide[4]["content"]
    assert "目标达成率：100% 及以上；奖金系数：1.2" in by_slide[5]["content"]


def test_text_markdown_and_csv():
    md = "# 制度\n\n## 报销\n出差结束后\n15 个工作日内提交。\n\n- 附发票\n- 附行程单\n".encode()
    r = kp.parse("a.md", md)
    assert r["chunks"][0]["metadata"]["location"] == "制度 > 报销"
    assert "出差结束后15 个工作日内提交。" in r["chunks"][0]["content"] or "出差结束后 15" in r["chunks"][0]["content"]
    csv_bytes = "等级,折扣\nA,8%\nB,5%\n".encode("gb18030")
    r = kp.parse("折扣.csv", csv_bytes)
    assert r["chunks"][0]["content"] == "等级：A；折扣：8%\n等级：B；折扣：5%"
    assert r["chunks"][0]["metadata"]["sheet"] == "折扣"


def test_long_paragraphs_are_split_by_sentence():
    para = "".join(f"第{i}句话讲的是一条规定, 内容比较长需要切开。" for i in range(80))
    chunks = kp.chunk_blocks([kp.Block(para, ("page", 1), {"page": 1, "location": "第 1 页"})])
    assert len(chunks) > 3
    assert all(c["chars"] <= kp.MAX_LEN for c in chunks)
    assert all(c["content"].endswith("。") for c in chunks[:-1]), "按句子边界切"
    assert "".join(c["content"] for c in chunks) == para


def test_parse_errors():
    with pytest.raises(kp.ParseError) as e:
        kp.parse("旧版.doc", b"x")
    assert e.value.code == "kb.legacy_format" and ".docx" in e.value.message
    with pytest.raises(kp.ParseError) as e:
        kp.parse("a.exe", b"x")
    assert e.value.code == "kb.unsupported"
    with pytest.raises(kp.ParseError) as e:
        kp.parse("a.txt", b"")
    assert e.value.code == "kb.empty"
    with pytest.raises(kp.ParseError) as e:
        kp.parse("a.txt", b"   \n\n  ")
    assert e.value.code == "kb.no_text"
    with pytest.raises(kp.ParseError) as e:
        kp.parse("a.docx", b"not a zip")
    assert e.value.code == "kb.corrupt"


def test_scanned_pdf_without_text_layer():
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.rect(100, 100, 200, 200, fill=1)       # 只有图形, 没有文字
    c.showPage()
    c.save()
    with pytest.raises(kp.ParseError) as e:
        kp.parse("扫描件.pdf", buf.getvalue())
    assert e.value.code == "kb.no_text" and "扫描件" in e.value.message


# ============================================================================ 问法与关键词
def test_question_kind():
    assert kt.question_kind("回款率怎么算?") == "knowledge"
    assert kt.question_kind("销售收入的口径是什么") == "knowledge"
    assert kt.question_kind("一线城市出差住宿标准是多少") == "knowledge"
    assert kt.question_kind("差旅报销有什么规定") == "knowledge"
    assert kt.question_kind("今年的回款率是多少") == "data"
    assert kt.question_kind("按财务口径的收入") == "data"
    assert kt.question_kind("上个月退货最多的客户") == "data"
    assert kt.question_kind("A级客户的折扣上限是多少") == "maybe"
    assert kt.question_kind("新品上市有什么激励政策") == "maybe"


def test_eval_questions_are_never_knowledge_questions():
    """验收集与泛化集都是数据问题: 不能被当成知识类问题改由资料回答。"""
    qs = []
    spec = yaml.safe_load((ROOT / "demo/acceptance.yaml").read_text(encoding="utf-8"))
    qs += [c["question"] for c in spec["cases"] + spec.get("guards", [])]
    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ("question", "q") and isinstance(v, str):
                    qs.append(v)
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for f in ("paraphrases.yaml", "recall.yaml"):
        walk(yaml.safe_load((ROOT / "services/ai/tests/fixtures" / f).read_text(encoding="utf-8")))
    assert len(qs) > 50
    assert [q for q in qs if kt.question_kind(q) == "knowledge"] == []


def test_query_tokens_split_on_question_words():
    assert kt.query_tokens("回款率的计算方法是什么?") == ["回款", "款率", "计算", "算方", "方法"]
    assert kt.query_tokens("DSO 是什么") == ["dso"]
    assert "率的" not in kt.query_tokens("回款率的定义")


# ============================================================================ 检索
class FakeEmbedder:
    """确定性的 “向量”: 按字的哈希装桶, 相同的字越多越像。"""
    model_name = "fake"
    dim = 64

    def encode(self, texts):
        m = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            for ch in t:
                m[i, hash(ch) % self.dim] += 1
        n = np.linalg.norm(m, axis=1, keepdims=True)
        n[n == 0] = 1
        return m / n


def _rows(parsed):
    rows, cid = [], 0
    for did, (name, r) in enumerate(parsed.items(), start=1):
        for c in r["chunks"]:
            cid += 1
            rows.append((did, os.path.splitext(name)[0], cid, c["ordinal"], c["content"], c["metadata"]))
    return rows


def test_keyword_only_search_and_doc_filter(parsed):
    rows = _rows(parsed)
    loads = []
    idx = KbIndex(None, None, loader=lambda ids: loads.append(sorted(ids)) or [r for r in rows if r[0] in ids])
    r = idx.search("回款率怎么算?", [1, 2, 3, 4], k=3)
    assert r["mode"] == "keyword" and r["kind"] == "knowledge"
    top = r["hits"][0]
    assert top["title"] == "销售指标口径手册" and top["location"].endswith("3.1 回款率")
    assert top["relevant"] and top["vector"] is None and set(top["matched"]) >= {"回款", "款率"}
    # 只在可见文档里检索: 口径手册 (id 1) 不可见时不会返回它的片段
    r = idx.search("回款率怎么算?", [2, 3, 4], k=3)
    assert all(h["document_id"] != 1 for h in r["hits"])
    assert loads == [[1, 2, 3, 4]], "已加载的文档不重复读取"
    # 无关问题没有相关片段
    assert not any(h["relevant"] for h in idx.search("员工食堂几点开饭", [1, 2, 3, 4])["hits"])


def test_reload_and_drop(parsed):
    rows = _rows(parsed)
    store = {"rows": [r for r in rows if r[0] == 1]}
    idx = KbIndex(None, FakeEmbedder(), loader=lambda ids: [r for r in store["rows"] if r[0] in ids])
    assert idx.load([1])["chunks"] == 7
    store["rows"] = store["rows"][:2]                   # 重新解析后片段变了
    assert idx.load([1])["chunks"] == 2
    idx.drop([1])
    assert idx.loaded() == []


@pytest.fixture(scope="module")
def real_index(parsed):
    from askdata.vector import embed
    e = embed.from_env()
    if e is None:
        pytest.skip("没有本地向量模型")
    rows = _rows(parsed)
    return KbIndex(None, e, loader=lambda ids: [r for r in rows if r[0] in ids])


@pytest.mark.parametrize("q,want", [
    ("回款率怎么算?", "回款率 = 当期实际回款金额"),
    ("一线城市出差住宿标准是多少", "600 元"),
    ("出差住酒店每晚能报多少钱", "600 元"),
    ("A级客户的折扣上限是多少", "折扣上限：8%"),
    ("连锁药店返利怎么结算", "返利按季度结算"),
    ("新品上市有什么激励政策", "1.5 倍"),
    ("销售代表怎么考核", "权重 70%"),
    ("DSO是什么", "简称 DSO"),
    ("报销需要谁审批", "大区总监审批"),
    ("营业收入是什么口径", "营业收入"),
])
def test_real_model_finds_the_right_passage(real_index, q, want):
    top = real_index.search(q, [1, 2, 3, 4], k=3)["hits"][0]
    assert top["relevant"] and want in top["content"], (q, top)


@pytest.mark.parametrize("q", ["我们的市场份额是多少?", "今天天气怎么样", "公司的年假有几天", "质量偏差怎么处理",
                               "合格率怎么样", "上个月退货最多的客户", "研发投入占比是多少", "员工食堂几点开饭",
                               "华东大区今年的销售收入"])
def test_real_model_unrelated_questions_are_not_relevant(real_index, q):
    assert not any(h["relevant"] for h in real_index.search(q, [1, 2, 3, 4], k=3)["hits"]), q


# ============================================================================ 回答
SOURCES = [
    {"n": 1, "title": "销售指标口径手册", "location": "三、回款类指标 > 3.1 回款率", "strong": True,
     "content": "3.1 回款率\n回款率 = 当期实际回款金额 ÷ 当期应收账款金额 × 100%, 按月统计, 以财务确认到账日期为准。回款率低于 85% 的大区需在次月 10 日前提交回款改进计划。"},
    {"n": 2, "title": "2026年销售政策培训", "location": "第 4 张幻灯片", "strong": False,
     "content": "考核以目标达成率为主 (权重 70%), 回款率为辅 (权重 30%)"},
]


def test_llm_answer_with_citations():
    llm = llm_mod.Scripted([{"found": True, "text": "回款率 = 当期实际回款金额 ÷ 当期应收账款金额, 按月统计 [1]; 考核权重 30% [2]。", "cited": [1, 2]}])
    out = ka.answer(llm, "回款率怎么算", SOURCES)
    assert out["found"] and out["mode"] == "llm" and out["cited"] == [1, 2]
    sys_prompt, user = llm.prompts[0]
    assert "[编号]" in sys_prompt and json.loads(user)["sources"][0]["n"] == 1
    assert len(out["llm_calls"]) == 1


def test_llm_answer_not_found_and_guards():
    out = ka.answer(llm_mod.Scripted([{"found": False, "text": "资料只有回款率的定义, 没有今年的数值。", "cited": []}]),
                    "今年的回款率是多少", SOURCES)
    assert out["found"] is False and out["mode"] == "llm"
    # 数字在资料里找不到 → 摘录
    out = ka.answer(llm_mod.Scripted([{"found": True, "text": "回款率低于 90% 要提交计划 [1]。", "cited": [1]}]), "回款率要求", SOURCES)
    assert out["mode"] == "extractive" and out["number_check"] == "failed" and "85%" in out["text"]
    # 引用编号越界 / 没有引用 → 摘录
    out = ka.answer(llm_mod.Scripted([{"found": True, "text": "按月统计 [7]。", "cited": [7]}]), "回款率怎么算", SOURCES)
    assert out["mode"] == "extractive" and out["citation_check"] == "failed"
    out = ka.answer(llm_mod.Scripted([{"found": True, "text": "按月统计。"}]), "回款率怎么算", SOURCES)
    assert out["mode"] == "extractive"
    # 模型出错 → 摘录
    out = ka.answer(llm_mod.Scripted([llm_mod.LLMError("boom")]), "回款率怎么算", SOURCES)
    assert out["mode"] == "extractive" and out["found"] and "llm_error" in out


def test_extractive_answer_without_llm():
    out = ka.answer(None, "回款率怎么算", SOURCES)
    assert out["found"] and out["mode"] == "extractive" and out["cited"] == [1]
    assert out["text"].startswith("回款率 = 当期实际回款金额") and out["text"].endswith("[1]")
    weak = [dict(s, strong=False) for s in SOURCES]
    assert ka.answer(None, "回款率怎么算", weak)["found"] is False, "没有足够相关的片段时不摘录"
    assert ka.answer(None, "x", [])["found"] is False


def test_numbers_supported():
    assert ka.numbers_supported("不超过 600 元 [1]", [{"content": "住宿费每晚不超过 600 元"}])
    assert not ka.numbers_supported("不超过 650 元 [1]", [{"content": "住宿费每晚不超过 600 元"}])
    assert ka.numbers_supported("1. 附发票 2. 附行程单 [1]", [{"content": "附发票与行程单"}]), "小序号不检查"
    assert ka.numbers_supported("按 1.50 倍计入 [1]", [{"content": "按 1.5 倍计入"}])


# ============================================================================ 口径建议
OBJECTS = {"metrics": [{"ref": "metric.sales_revenue", "label": "销售收入", "synonyms": ["营收"], "definition": "已完成订单的不含税销售金额"},
                       {"ref": "metric.avg_order_value", "label": "单均金额"}],
           "dimensions": [{"ref": "dim.region", "label": "大区", "synonyms": ["区域"]}]}
CHUNKS = [{"n": 1, "title": "口径手册", "location": "2.1 销售收入",
           "content": "销售收入指已完成订单的不含税销售金额, 不扣减退货, 按下单日期统计。业务部门也常说“营业收入”或“开票收入”。"},
          {"n": 2, "title": "口径手册", "location": "3.1 回款率",
           "content": "回款率 = 当期实际回款金额 ÷ 当期应收账款金额 × 100%, 按月统计, 也叫回款比例。"}]


def test_extract_grounding_and_merge():
    resp = {"synonyms": [{"text": "营业收入", "target": "metric.sales_revenue", "n": 1, "quote": "也常说“营业收入”"},
                         {"text": "开票收入", "target": "metric.sales_revenue", "n": 1, "quote": "编的原文"},
                         {"text": "流水", "target": "metric.sales_revenue", "n": 1},            # 原文里没有 → 丢弃
                         {"text": "营业收入", "target": "metric.nope", "n": 1},                  # 对象不存在 → 丢弃
                         {"text": "营业收入", "target": "metric.sales_revenue", "n": 1}],        # 重复 → 合并
            "definitions": [{"ref": "metric.sales_revenue", "text": "已完成订单的不含税销售金额, 不扣减退货, 按下单日期统计。", "n": 1},
                            {"ref": "dim.region", "text": "维度不收口径说明", "n": 1}],
            "new_metrics": [{"label": "回款率", "definition": "当期实际回款金额 ÷ 当期应收账款金额", "synonyms": ["回款比例", "现金率"], "n": 2},
                            {"label": "编出来的指标", "definition": "x", "n": 2}]}
    llm = llm_mod.Scripted([resp])
    out = kx.suggest(llm, CHUNKS, OBJECTS)
    assert [(s["text"], s["target"]) for s in out["synonyms"]] == [("营业收入", "metric.sales_revenue"), ("开票收入", "metric.sales_revenue")]
    assert out["synonyms"][1]["quote"].startswith("销售收入指") or "开票收入" in out["synonyms"][1]["quote"], "编造的原文换成片段里的句子"
    assert [d["ref"] for d in out["definitions"]] == ["metric.sales_revenue"]
    assert out["new_metrics"] == [{"label": "回款率", "definition": "当期实际回款金额 ÷ 当期应收账款金额", "synonyms": ["回款比例"],
                                   "n": 2, "quote": "回款率 = 当期实际回款金额 ÷ 当期应收账款金额 × 100%, 按月统计, 也叫回款比例。"}]
    assert out["batches"] == 1 and out["failed_batches"] == 0
    ctx = json.loads(llm.prompts[0][1])["objects"]
    assert ctx["metrics"][1] == {"ref": "metric.avg_order_value", "label": "单均金额"}, "空字段不发给模型"


def test_extract_batches_in_parallel_and_tolerates_failures(monkeypatch):
    monkeypatch.setattr(kx, "BATCH_CHARS", 60)
    chunks = [dict(CHUNKS[0], n=i) for i in range(1, 5)]

    class Flaky:
        model = "flaky"

        def __init__(self):
            self.n = 0

        def complete_json(self, system, user, *, max_tokens=2000):
            self.n += 1
            batch = json.loads(user)["chunks"]
            if batch[0]["n"] == 2:
                raise llm_mod.LLMError("boom")
            return {"synonyms": [{"text": "营业收入", "target": "metric.sales_revenue", "n": batch[0]["n"]}]}, {}

    out = kx.suggest(Flaky(), chunks, OBJECTS)
    assert out["batches"] == 4 and out["failed_batches"] == 1
    assert len(out["synonyms"]) == 1, "跨批次去重"


# ============================================================================ 接口
@pytest.fixture()
def client(monkeypatch):
    from askdata import app as app_mod
    monkeypatch.setenv("AI_PLANE_TOKEN", "t0k3n")
    monkeypatch.setattr(app_mod, "store", None)
    return TestClient(app_mod.app), app_mod


H = {"authorization": "Bearer t0k3n"}


def test_parse_endpoint(client, samples):
    c, _ = client
    r = c.post("/internal/v1/kb/parse", headers=H,
               json={"file_name": samples_mod.XLSX, "content_base64": base64.b64encode(samples[samples_mod.XLSX]).decode()})
    assert r.status_code == 200 and len(r.json()["chunks"]) == 2 and "ms" in r.json()
    r = c.post("/internal/v1/kb/parse", headers=H, json={"file_name": "a.doc", "content_base64": base64.b64encode(b"x").decode()})
    assert r.status_code == 422 and r.json()["error"]["code"] == "kb.legacy_format"
    r = c.post("/internal/v1/kb/parse", headers=H, json={"file_name": "a.txt", "content_base64": "@@@"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "kb.invalid_content"


def test_search_without_documents_only_classifies(client):
    c, _ = client
    r = c.post("/internal/v1/kb/search", headers=H, json={"query": "回款率怎么算", "doc_ids": []})
    assert r.status_code == 200 and r.json()["kind"] == "knowledge" and r.json()["hits"] == []


def test_answer_and_extract_endpoints(client, monkeypatch):
    c, app_mod = client
    st = app_mod.get_store()
    monkeypatch.setattr(st, "llm", None)
    r = c.post("/internal/v1/kb/answer", headers=H, json={"question": "回款率怎么算", "sources": SOURCES})
    assert r.status_code == 200 and r.json()["mode"] == "extractive" and r.json()["found"]
    r = c.post("/internal/v1/kb/extract", headers=H, json={"chunks": CHUNKS, "objects": OBJECTS})
    assert r.status_code == 409 and r.json()["error"]["code"] == "llm.unavailable"
    monkeypatch.setattr(st, "llm", llm_mod.Scripted([{"synonyms": [{"text": "营业收入", "target": "metric.sales_revenue", "n": 1}]}]))
    r = c.post("/internal/v1/kb/extract", headers=H, json={"chunks": CHUNKS, "objects": OBJECTS})
    assert r.status_code == 200 and r.json()["synonyms"][0]["text"] == "营业收入" and r.json()["model"] == "scripted"
