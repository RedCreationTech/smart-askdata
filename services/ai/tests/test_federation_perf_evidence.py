"""性能记录不能把后续请求失败或结果漂移算作有效响应。"""
import importlib.util
import json
from pathlib import Path
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "tools/e2e_federation_perf.py"
spec = importlib.util.spec_from_file_location("federation_perf_evidence", SCRIPT)
perf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(perf)


@pytest.mark.parametrize("second", [(500, {"error": "failed"}), (200, {"columns": [], "rows": [[2]]})])
def test_performance_rejects_later_failure_or_inconsistent_result(second):
    responses = iter([(200, {"columns": [], "rows": [[1]]}), second])
    with pytest.raises(RuntimeError):
        perf.timed(lambda: next(responses), 2)


def test_baseline_checks_target_database_not_just_results():
    sources = [
        {"code": "erp", "type": "postgresql", "conn": {**perf.PG_LOCAL, "database": "demo_erp"}},
        {"code": "qms", "type": "postgresql", "conn": {**perf.PG_LOCAL, "database": "demo_qms"}},
        {"code": "mes", "type": "mysql", "conn": dict(perf.MY_LOCAL)},
    ]
    call = lambda *_: (200, {"items": sources})
    perf.verify_baseline_sources(call)
    sources[1]["conn"]["port"] += 1
    with pytest.raises(RuntimeError, match="qms"):
        perf.verify_baseline_sources(call)


def test_round_evidence_records_each_response_and_failure():
    response = (200, {"columns": [{"name": "id"}], "rows": [[1]]})
    result = perf.timed(lambda: response, 2)
    assert [item["http_status"] for item in result["iterations"]] == [200, 200]
    assert result["iterations"][0]["result_sha256"] == result["iterations"][1]["result_sha256"]
    responses = iter([response, (502, {"error": {"code": "upstream.failed"}})])
    with pytest.raises(perf.BenchmarkError) as caught:
        perf.timed(lambda: next(responses), 2)
    assert caught.value.iterations[-1]["http_status"] == 502
    assert caught.value.iterations[-1]["error_code"] == "upstream.failed"


def test_memory_guard_stops_before_next_request_and_keeps_partial_evidence():
    state = {"queries": 0, "checks": 0}
    def guard():
        state["checks"] += 1
        if state["checks"] == 2:
            raise RuntimeError("Docker 可用内存不足")
    def query():
        state["queries"] += 1
        return 200, {"columns": [], "rows": [[1]]}
    with pytest.raises(perf.BenchmarkError) as caught:
        perf.timed(query, 3, guard)
    assert state["queries"] == 1
    assert caught.value.error_code == "resource.guard"
    assert len(caught.value.samples_ms) == 1
    assert caught.value.iterations[-1]["stage"] == "resource_guard"


def test_one_request_is_not_reported_as_a_p95_acceptance_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(perf, "client", lambda *_: lambda *_args: None)
    monkeypatch.setattr(perf, "verify_baseline_sources", lambda *_: None)
    monkeypatch.setattr(perf, "row_counts", lambda **_kw: {k: 20000 for k in perf.BENCH_VOLUME_QUERIES})
    monkeypatch.setattr(perf, "timed", lambda *_args: {"p95": 100, "first_result": [200, {"rows": [[1, 2, 3, 4]]}]})
    monkeypatch.setattr(perf, "bench_baseline", lambda: {"matched": 1, "feedback_qty": 2,
                                                         "failed_inspections": 3, "orders": 4})
    out = tmp_path / "smoke.json"
    monkeypatch.setattr(sys, "argv", ["perf", "--bench-only", "--runs", "1", "--out", str(out)])
    assert perf.main() == 1
    result = json.loads(out.read_text())
    assert result["verdict"]["measurement_sufficient"] is False
    assert result["verdict"]["bench_p95_le_5s"] is None


def test_later_case_failure_persists_earlier_case_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(perf, "client", lambda *_: lambda *_args: None)
    monkeypatch.setattr(perf, "verify_baseline_sources", lambda *_: None)
    monkeypatch.setattr(perf, "row_counts", lambda **_kw: {k: 20000 for k in perf.BENCH_VOLUME_QUERIES})
    responses = iter([{"runs": 20, "p95": 100, "samples_ms": [100],
                       "first_result": [200, {"rows": [[1]]}]},
                      perf.BenchmarkError("later failure", iteration=2, samples_ms=[99], http_status=502)])
    def timed(*_args):
        result = next(responses)
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(perf, "timed", timed)
    out = tmp_path / "failed.json"
    monkeypatch.setattr(sys, "argv", ["perf", "--out", str(out)])
    assert perf.main() == 1
    result = json.loads(out.read_text())
    assert result["failed_case"] == "relational_3_source_big_join"
    assert result["http_status"] == 502 and result["successful_runs"] == 1
    assert result["completed_cases"]["bench_3_source_10k_join"]["p95"] == 100
