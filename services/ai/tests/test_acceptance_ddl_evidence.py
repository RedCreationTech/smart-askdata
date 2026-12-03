"""验收脚本必须区分生成成功与真实执行、回读成功。"""
import importlib.util
import json
from pathlib import Path
import sys


SCRIPT = Path(__file__).resolve().parents[3] / "tools/e2e_ddl_nl.py"
spec = importlib.util.spec_from_file_location("acceptance_ddl_nl", SCRIPT)
ddl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ddl)


def test_successful_generation_does_not_mask_failed_readback(tmp_path, monkeypatch):
    case = {"target": "postgresql", "ds_type": "postgresql", "table": "nl_student",
            "intent": "student", "must": {"id": "integer"}}
    monkeypatch.setattr(ddl, "CASES", [case])
    datasource_types = ["postgresql", "mysql", "dameng", "kingbase", "neo4j"]
    sources = [{"type": t, "id": i, "code": t} for i, t in enumerate(datasource_types)]
    applied = []

    def fake_call(path, body=None, method=None):
        if path == "/api/v1/datasources":
            return 200, sources
        if path.endswith("/draft"):
            return 200, {"target": "postgresql", "ddl": ["CREATE TABLE x (id integer)"],
                         "ir": {"table": body["table"], "columns": [{"name": "id", "type": "integer"}]}}
        applied.append(body)
        return 200, {"executed": 1, "statements": ["CREATE TABLE x (id integer)"],
                     "readback": {"ok": False, "reason": "table_not_found"}}

    monkeypatch.setattr(ddl, "session", lambda *_: fake_call)
    out = tmp_path / "evidence.json"
    monkeypatch.setattr(sys, "argv", ["e2e_ddl_nl.py", "--out", str(out), "--execute",
                                      "--target", "postgresql=postgresql"])
    assert ddl.main() == 1
    evidence = json.loads(out.read_text())
    assert evidence["passed"] == 1
    assert evidence["execution_passed"] == 0
    assert evidence["execution_failed"] == 1
    assert evidence["cases"][0]["execution"]["readback"]["reason"] == "table_not_found"
    assert applied[0]["confirm"] is True


def test_execution_requires_explicit_targets(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["e2e_ddl_nl.py", "--execute"])
    try:
        ddl.main()
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("未指定五类靶库时不能执行")


def test_dameng_dialect_check_distinguishes_serial_column_name_from_type():
    assert not ddl.dialect_checks("dameng", ['CREATE TABLE "t" ("serial_no" varchar(16))'], [])
    assert ddl.dialect_checks("dameng", ['CREATE TABLE "t" ("id" serial PRIMARY KEY)'], [])
