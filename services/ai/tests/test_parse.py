"""多模态/半结构化解析: 格式识别、内置解析、沙箱、LLM 代码生成重试、落库接口。"""
import base64
import json
import os

import pytest

from askdata.parse import builtin, detect, files, sandbox

CSV_DIRTY = "\ufeff姓名,成绩,备注\n张三,95,\"优秀, 班级第一\"\n\n李四,88,\"含\"\"引号\"\"\"\n王五,,缺考\n"
LOG_TEXT = """2026-10-26 08:00:01 INFO module=sensor temp=36.5 status=ok 采集完成
2026-10-26 08:00:02 WARN module=sensor temp=41.2 status=high 温度偏高
2026-10-26 08:00:03 ERROR module=link retry=3 连接中断
"""
MD_TEXT = """| 序号 | 项目 | 结果 |
| --- | --- | --- |
| 1 | 振动 | 正常 |
| 2 | 温度 | 偏高 \\| 复测 |
"""
JSON_TEXT = json.dumps([{"id": 1, "name": "甲", "meta": {"g": 1}}, {"id": 2, "name": "乙"}], ensure_ascii=False)
JSONL_TEXT = '{"id": 1, "v": 2}\n{"id": 2, "v": 3}\n'
KV_TEXT = """设备编号: ZZ-001
试验日期：2026-10-20
结论: 合格
"""
FREE_TEXT = """一、试验目的
验证样机在高温环境下的可靠性。
二、试验结果
1 号样机运行 72 小时无故障, 2 号样机第 30 小时出现温度异常。
"""
YAML_RECORDS = """# 产线批次清单
batches:
  - batch_no: B25010001
    product: 液压泵
    qty: 3
    note: "含, 逗号"
  - batch_no: B25010002
    product: 伺服阀
    qty: 5
"""
YAML_LIST = """- batch_no: B25010001
  qty: 3
- batch_no: B25010002
  qty: 5
"""
YAML_CONFIG = """service:
  name: 智治引擎
  limits:
    cpu: 2
    mem: 4G
  features:
    - federation
    - graphmine
"""
YAML_MULTI_DOC = """- id: 1
  name: 甲
---
- id: 2
  name: 乙
"""
XML_RECORDS = """<?xml version="1.0" encoding="UTF-8"?>
<records>
  <record id="1"><name>液压泵</name><qty>3</qty></record>
  <record id="2"><name>伺服阀</name><qty>5</qty></record>
</records>
"""
XML_NAMESPACED = """<ns:batchList xmlns:ns="http://x.example/p">
  <ns:batch code="B1"><ns:item>甲</ns:item><ns:item>乙</ns:item></ns:batch>
  <ns:batch code="B2"><ns:item>丙</ns:item></ns:batch>
</ns:batchList>
"""
XML_CONFIG = '<config><server host="10.0.0.1"><port>8080</port><tls>true</tls></server></config>'
XML_BROKEN = "<records><record>a</record>"
XML_WITH_DTD = '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x "y">]><r><a>1</a><a>2</a></r>'


# ============================================================================ 识别
@pytest.mark.parametrize("text,fmt", [
    (CSV_DIRTY, "csv"),
    (JSON_TEXT, "json"),
    (JSONL_TEXT, "jsonl"),
    (YAML_RECORDS, "yaml"),
    (YAML_LIST, "yaml"),
    (YAML_CONFIG, "yaml"),
    (YAML_MULTI_DOC, "yaml"),
    (XML_RECORDS, "xml"),
    (XML_NAMESPACED, "xml"),
    (XML_CONFIG, "xml"),
    (XML_BROKEN, "text"),      # 结构不合法 → 不认领, 留给大模型
    (XML_WITH_DTD, "text"),    # 含 DTD/实体声明 → 不认领也不执行
    (KV_TEXT, "kv"),           # 平铺 key: value 仍走键值对, 不被 YAML 抢走
    (LOG_TEXT, "log"),
    (MD_TEXT, "markdown"),
    (KV_TEXT, "kv"),
    (FREE_TEXT, "text"),
])
def test_detect_formats(text, fmt):
    d = detect.detect(text)
    assert d["format"] == fmt, (d, fmt)
    assert 0 < d["confidence"] <= 1


def test_time_colon_in_prose_is_not_a_key_value_separator():
    text = "传感器 S-09 在 08:30 记录温度 36.8 摄氏度；09:30 复测为 37.1 摄氏度。"
    assert detect.detect(text)["format"] == "text"
    assert detect.detect(text.replace(":", "："))["format"] == "text"
    assert detect.detect("时间:08:30\n设备:S-09")["format"] == "kv"


def test_detect_gbk_and_utf16():
    gbk = "姓名,成绩\n张三,95\n".encode("gbk")
    text, enc = detect.decode(gbk)
    assert enc == "gb18030" and "张三" in text
    assert detect.detect(text)["format"] == "csv"
    bom, enc2 = detect.decode("a,b\n1,2\n".encode("utf-16"))
    assert enc2 == "utf-16" and detect.detect(bom)["format"] == "csv"


def test_bom_and_nested_quotes_survive():
    text, enc = detect.decode(CSV_DIRTY.encode("utf-8"))
    assert enc == "utf-8-sig"
    out = builtin.parse("csv", text, {"delimiter": ","})
    assert out["columns"] == ["姓名", "成绩", "备注"]
    assert out["row_count"] == 3
    assert out["rows"][0][2] == "优秀, 班级第一"
    assert out["rows"][1][2] == '含"引号"'


# ============================================================================ 内置解析
def test_json_flattens_nested_and_unions_keys():
    out = builtin.parse("json", JSON_TEXT)
    assert out["columns"] == ["id", "name", "meta"]
    assert out["rows"][0][2] == '{"g": 1}' and out["rows"][1][2] is None


def test_json_wrapper_list():
    obj = {"data": [{"a": 1}, {"a": 2}], "total": 2}
    out = builtin.parse("json", json.dumps(obj))
    assert out["columns"] == ["a"] and out["rows"] == [[1], [2]]


def test_log_extracts_levels_and_kv():
    out = builtin.parse("log", LOG_TEXT)
    assert out["columns"][:2] == ["timestamp", "level"]
    assert {"module", "temp", "status", "retry", "message"} <= set(out["columns"])
    assert out["rows"][1][1] == "WARN"
    assert out["rows"][2][out["columns"].index("retry")] == "3"


def test_markdown_table_escaped_pipe():
    out = builtin.parse("markdown", MD_TEXT)
    assert out["columns"] == ["序号", "项目", "结果"]
    assert out["rows"][1][2] == "偏高 | 复测"


def test_kv_pairs():
    out = builtin.parse("kv", KV_TEXT)
    assert out["columns"] == ["key", "value"]
    assert ["设备编号", "ZZ-001"] in out["rows"]
    assert out["row_count"] == 3


def test_yaml_wrapper_list_of_records():
    out = builtin.parse("yaml", YAML_RECORDS)
    assert out["columns"] == ["batch_no", "product", "qty", "note"]
    assert out["rows"][0] == ["B25010001", "液压泵", 3, "含, 逗号"]
    assert out["rows"][1][3] is None
    assert out["root"] == "batches" and out["requires_llm"] is False


def test_yaml_top_level_list():
    out = builtin.parse("yaml", YAML_LIST)
    assert out["columns"] == ["batch_no", "qty"]
    assert out["row_count"] == 2


def test_yaml_config_tree_becomes_path_value():
    out = builtin.parse("yaml", YAML_CONFIG)
    assert out["columns"] == ["path", "value"]
    assert ["service.limits.cpu", 2] in out["rows"]
    assert ["service.features[1]", "graphmine"] in out["rows"]


def test_yaml_multi_document():
    det = detect.detect(YAML_MULTI_DOC)
    assert det["meta"]["documents"] == 2
    out = builtin.parse("yaml", YAML_MULTI_DOC)
    assert out["columns"] == ["id", "name"] and out["row_count"] == 2


def test_yaml_broken_syntax_is_not_claimed():
    broken = "batches:\n  - a: 1\n   - b: 2\n"  # 缩进不齐, YAML 解析不了
    assert detect.detect(broken)["format"] != "yaml"  # 退回 kv, 而不是冒充 YAML
    with pytest.raises(builtin.ParseError) as e:
        builtin.parse("yaml", broken)
    assert e.value.code == "parse.yaml_invalid"


def test_xml_records_from_repeated_siblings():
    out = builtin.parse("xml", XML_RECORDS)
    assert out["columns"] == ["id", "name", "qty"]
    assert out["rows"] == [["1", "液压泵", "3"], ["2", "伺服阀", "5"]]
    assert out["root"] == "records/record" and out["shape"] == "records"


def test_xml_namespace_stripped_and_repeated_children_kept():
    out = builtin.parse("xml", XML_NAMESPACED)
    assert out["columns"] == ["code", "item"]
    assert out["rows"][0] == ["B1", '["甲", "乙"]']
    assert out["rows"][1] == ["B2", "丙"]


def test_xml_config_tree_becomes_path_value():
    out = builtin.parse("xml", XML_CONFIG)
    assert out["columns"] == ["path", "value"]
    assert ["/config/server@host", "10.0.0.1"] in out["rows"]
    assert ["/config/server/port", "8080"] in out["rows"]


def test_xml_dtd_is_refused_not_executed():
    with pytest.raises(builtin.ParseError) as e:
        builtin.parse("xml", XML_WITH_DTD)
    assert e.value.code == "parse.xml_unsafe"


def test_xml_broken_structure_reports_parse_error():
    with pytest.raises(builtin.ParseError) as e:
        builtin.parse("xml", XML_BROKEN)
    assert e.value.code == "parse.xml_invalid"


def test_csv_missing_values_and_uneven_rows():
    out = builtin.parse("csv", "a,b,c\n1,2\n3,4,5,6\n", {"delimiter": ","})
    assert out["rows"] == [["1", "2", None], ["3", "4", "5"]]


def test_text_format_requires_llm():
    out = builtin.parse("text", FREE_TEXT)
    assert out["requires_llm"] is True and out["columns"] == []


# ============================================================================ 沙箱
GOOD_CODE = """
import re
def parse(text):
    rows = []
    for line in text.splitlines():
        m = re.match(r"(\\S+)\\s+(.+)", line.strip())
        if m:
            rows.append([m.group(1), m.group(2)])
    return {"columns": ["key", "value"], "rows": rows}
"""


def test_sandbox_runs_generated_code():
    out = sandbox.run(GOOD_CODE, "a 1\nb 2\n")
    assert out["columns"] == ["key", "value"]
    assert out["rows"] == [["a", "1"], ["b", "2"]]
    assert out["elapsed_ms"] >= 0


@pytest.mark.parametrize("bad", [
    "import os\ndef parse(t): return {'columns': [], 'rows': []}",
    "def parse(t):\n    return open('/etc/passwd').read()",
    "def parse(t):\n    return t.__class__.__mro__",
    "def parse(t):\n    import socket",
    "def not_parse(t):\n    return {}",
    "def parse(t):\n    return eval('1')",
    "def parse(t)\n    return 1",
])
def test_sandbox_rejects_unsafe_code(bad):
    with pytest.raises(sandbox.SandboxError):
        sandbox.check_code(bad)


def test_sandbox_timeout():
    with pytest.raises(sandbox.SandboxError) as ei:
        sandbox.run("def parse(t):\n    while True:\n        pass\n", "x", timeout_ms=1200)
    assert ei.value.code == "parse.timeout"


def test_sandbox_captures_prints_and_caps_rows():
    code = "def parse(t):\n    print('debug')\n    return {'columns': ['a'], 'rows': [[i] for i in range(10)]}"
    out = sandbox.run(code, "x", max_rows=3)
    assert out["row_count"] == 3 and out["truncated"] is True
    assert "debug" in out["logs"]


# ============================================================================ LLM 代码生成 (重试/自修复)
class _Scripted:
    def __init__(self, responses):
        self.responses, self.model = list(responses), "scripted"

    def complete_json(self, system, user, *, max_tokens=2000):
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r, {"in_tokens": 1, "out_tokens": 1}


def test_author_auto_fixes_after_bad_code():
    from askdata.parse import author

    bad = {"code": "def parse(text):\n    return {'columns': ['x'], 'rows': []}"}
    good = {"code": GOOD_CODE, "notes": "按行拆分"}
    llm = _Scripted([bad, good, {"valid": True, "issues": []}])
    out = author.generate(llm, "a 1\nb 2\n", max_attempts=2)
    assert out["attempts"] == 2 and out["fixed"] is True
    assert out["preview"]["rows"] == [["a", "1"], ["b", "2"]]
    assert out["review"]["status"] == "ai_reviewed"


def test_author_retries_a_parser_that_stops_at_the_row_limit():
    from askdata.parse import author

    clipped = "def parse(t):\n    rows=[]\n    for v in t.splitlines():\n        rows.append([v])\n        if len(rows)>=50000: break\n    return {'columns':['value'],'rows':rows}"
    llm = _Scripted([{"code": clipped}, {"code": GOOD_CODE}, {"valid": True, "issues": []}])
    assert author.generate(llm, "a 1\nb 2", max_attempts=2)["attempts"] == 2


def test_sandbox_reports_incomplete_and_rejects_malformed_output():
    from askdata.parse import sandbox

    code = "def parse(t): return {'columns':['a'],'rows':[[1]],'truncated':True}"
    assert sandbox.run(code, "x")["truncated"]
    for invalid in ("{'columns':['a','b'],'rows':[[1]]}", "{'columns':['a','a'],'rows':[[1,2]]}"):
        with pytest.raises(sandbox.SandboxError):
            sandbox.run("def parse(t): return " + invalid, "x")


def test_author_retries_when_review_finds_wrong_value():
    from askdata.parse import author

    wrong = {"code": "def parse(text):\n    return {'columns': ['key'], 'rows': [['wrong']]}"}
    right = {"code": "def parse(text):\n    return {'columns': ['key'], 'rows': [['right']]}"}
    llm = _Scripted([wrong, {"valid": False, "issues": ["字段值与原文不一致"]},
                     right, {"valid": True, "issues": []}])
    out = author.generate(llm, "right", columns=["key"], max_attempts=2)
    assert out["attempts"] == 2 and out["fixed"] is True
    assert out["preview"]["rows"] == [["right"]]
    assert out["review"]["scope"] == "preview"


def test_author_discloses_review_unavailable():
    from askdata.parse import author

    llm = _Scripted([{"code": GOOD_CODE}, RuntimeError("review unavailable")])
    out = author.generate(llm, "a 1\n", max_attempts=1)
    assert out["review"]["status"] == "unavailable"


def test_source_evidence_distinguishes_unique_ambiguous_and_derived_values():
    from askdata.parse.author import _literal_evidence

    evidence = _literal_evidence("设备 A，设备 B，共 2 台", {
        "columns": ["device", "kind", "count", "missing"], "rows": [["A", "设备", 3, None]]})
    assert [e["status"] for e in evidence] == ["matched", "ambiguous", "not_literal", "missing_value"]
    assert evidence[0]["start"] == 3 and evidence[0]["end"] == 4
    assert all("start" not in e for e in evidence[1:])


def test_author_requires_columns_match():
    from askdata.parse import author

    llm = _Scripted([{"code": GOOD_CODE}])
    with pytest.raises(sandbox.SandboxError):
        author.generate(llm, "a 1\n", columns=["wrong"], max_attempts=1)


# ============================================================================ 文件输入
def test_file_input_decodes_text_and_documents():
    b64 = base64.b64encode("a,b\n1,2\n".encode("utf-8")).decode()
    src = files.to_text(file_name="x.csv", content_base64=b64)
    assert src["source"] == "file" and src["text"].startswith("a,b")
    from askdata.kb import parse as kb_parse
    assert kb_parse is not None


def test_file_input_rejects_empty():
    with pytest.raises(files.InputError):
        files.to_text(file_name="x.csv", content_base64="")


# ============================================================================ HTTP
@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    from conftest import DEFAULT_DS, ROOT

    from askdata import app as appmod

    os.environ.update({"AI_PLANE_TOKEN": "t0k3n", "PLAN_SIGNING_KEY": "k",
                       "ASKDATA_RELEASE_FILE": str(ROOT / "demo/semantic_model.json"),
                       "ASKDATA_DATASOURCES": json.dumps(DEFAULT_DS)})
    os.environ.pop("ASKDATA_META_DSN", None)
    os.environ.pop("ASKDATA_LLM_PROVIDER", None)
    appmod.store = None
    return TestClient(appmod.app)


H = {"Authorization": "Bearer t0k3n"}


def test_http_detect_csv(client):
    r = client.post("/internal/v1/parse/detect", headers=H, json={"text": CSV_DIRTY, "limit": 2})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["detect"]["format"] == "csv" and body["requires_llm"] is False
    assert body["parse"]["columns"] == ["姓名", "成绩", "备注"]
    assert len(body["parse"]["rows"]) == 2 and body["parse"]["row_count"] == 3


def test_http_detect_free_text_needs_llm(client):
    r = client.post("/internal/v1/parse/detect", headers=H, json={"text": FREE_TEXT})
    assert r.status_code == 200
    assert r.json()["requires_llm"] is True


def test_http_codegen_without_llm(client):
    r = client.post("/internal/v1/parse/codegen", headers=H, json={"text": FREE_TEXT})
    assert r.status_code == 409


def test_http_run_ok_and_blocked(client):
    ok = client.post("/internal/v1/parse/run", headers=H, json={"code": GOOD_CODE, "text": "a 1\n"})
    assert ok.status_code == 200 and ok.json()["rows"] == [["a", "1"]]
    bad = client.post("/internal/v1/parse/run", headers=H,
                      json={"code": "def parse(t):\n    return open('/etc/passwd').read()", "text": "x"})
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "parse.call_forbidden"


def test_http_load_unconfigured(client):
    r = client.post("/internal/v1/parse/load", headers=H,
                    json={"datasource": "nope", "table": "t", "columns": ["a"], "rows": [["1"]]})
    assert r.status_code == 502
    assert r.json()["error"]["code"] == "datasource.not_configured"


def test_http_load_reparses_original_input_instead_of_preview_rows(client, monkeypatch):
    """回归：页面只预览 1000 行时，入库仍必须使用原始输入的全部行。"""
    from askdata import app as appmod

    captured = {}

    def fake_load(_conns, _datasource, table, columns, rows, **_kwargs):
        captured.update(table=table, columns=columns, rows=rows)
        return {"inserted": len(rows), "table": table, "schema": "public", "total_rows": len(rows)}

    monkeypatch.setattr(appmod.parse_load, "load", fake_load)
    text = "id,name\n" + "".join(f"{i},item-{i}\n" for i in range(1505))
    r = client.post("/internal/v1/parse/load", headers=H,
                    json={"datasource": "erp", "table": "full_import", "text": text,
                          "columns": ["id", "name"], "create": True})
    assert r.status_code == 200, r.text
    assert r.json()["inserted"] == 1505
    assert r.json()["parse"] == {"mode": "builtin", "format": "csv", "file_name": None,
                                   "parsed_rows": 1505, "full_parse": True}
    assert len(captured["rows"]) == 1505 and captured["rows"][-1] == ["1504", "item-1504"]


def test_http_export_reparses_all_rows(client):
    text = "id,name\n" + "".join(f"{i},item-{i}\n" for i in range(1205))
    r = client.post("/internal/v1/parse/export", headers=H,
                    json={"text": text, "output_format": "json"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["row_count"] == 1205 and body["file_name"] == "parsed_data.json"
    records = json.loads(body["content"])
    assert len(records) == 1205 and records[-1] == {"id": "1204", "name": "item-1204"}


def test_csv_reports_source_lines_and_prevents_loss_on_export_and_load(client):
    csv_text = 'id,note\r\n1,"first\r\nsecond"\r\n2\r\n3,x,extra\r\n,\r\n'
    file = {"file_name": "batch.csv", "content_base64": base64.b64encode(csv_text.encode()).decode()}
    resp = client.post("/internal/v1/parse/detect", headers=H, json={**file, "limit": 1})
    assert resp.status_code == 200, resp.text
    frame = resp.json()["parse"]
    assert frame["rows"] == [["1", "first\r\nsecond"]]
    assert frame["row_count"] == 4 and frame["width_error_count"] == 2
    assert frame["width_errors"] == [{"line": 4, "actual": 1, "expected": 2},
                                     {"line": 5, "actual": 3, "expected": 2}]
    for route, extra in [("export", {"output_format": "csv"}), ("load", {"datasource": "erp", "table": "batch"})]:
        reply = client.post("/internal/v1/parse/" + route, headers=H, json={**file, **extra})
        assert reply.status_code == 422 and "parse.csv_width" in reply.text


def test_csv_unterminated_quote_reports_record_start():
    with pytest.raises(builtin.ParseError, match="第 3 行") as exc:
        builtin.parse("csv", 'id,note\n1,ok\n2,"open\nnew line', {"delimiter": ","})
    assert exc.value.code == "parse.csv_syntax"
