"""准确率脚本不能忽略请求失败或额外生成的记录。"""
import importlib.util
from pathlib import Path
import urllib.error


SCRIPT = Path(__file__).resolve().parents[3] / "demo/verify_parse.py"
spec = importlib.util.spec_from_file_location("verify_parse_acceptance", SCRIPT)
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)

SAMPLE = {"name": "test.csv", "cls": "csv", "fmt": "csv", "encoding": "utf-8",
          "text": "id\n1\n", "columns": ["id"], "rows": [["1"]]}


def test_failed_request_keeps_expected_cells_in_denominator(monkeypatch):
    # HTTPError.read 在实际响应中读取字节；构造相同接口但不触网。
    import io
    def fail_with_body(*_args, **_kwargs):
        raise urllib.error.HTTPError("url", 503, "unavailable", {}, io.BytesIO(b"error"))

    monkeypatch.setattr(verify, "post", fail_with_body)
    result = verify.run_sample(SAMPLE)
    assert result["cell_total"] == 1
    assert result["cell_hit"] == 0
    assert result["rows_ok"] is False


def test_extra_rows_cannot_be_counted_as_full_success(monkeypatch):
    monkeypatch.setattr(verify, "post", lambda *_args, **_kwargs: {
        "detect": {"format": "csv", "confidence": 1}, "requires_llm": False,
        "parse": {"columns": ["id"], "rows": [["1"], ["2"]]}})
    result = verify.run_sample(SAMPLE)
    assert result["cell_hit"] == result["cell_total"] == 1
    assert result["rows_ok"] is False
    assert result["ok"] is False
