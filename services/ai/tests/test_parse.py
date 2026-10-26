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


# ============================================================================ 识别
@pytest.mark.parametrize("text,fmt", [
    (CSV_DIRTY, "csv"),
    (JSON_TEXT, "json"),
    (JSONL_TEXT, "jsonl"),
    (LOG_TEXT, "log"),
    (MD_TEXT, "markdown"),
    (KV_TEXT, "kv"),
    (FREE_TEXT, "text"),
])
def test_detect_formats(text, fmt):
    d = detect.detect(text)
    assert d["format"] == fmt, (d, fmt)
    assert 0 < d["confidence"] <= 1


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
    llm = _Scripted([bad, good])
    out = author.generate(llm, "a 1\nb 2\n", max_attempts=2)
    assert out["attempts"] == 2 and out["fixed"] is True
    assert out["preview"]["rows"] == [["a", "1"], ["b", "2"]]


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
