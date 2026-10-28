"""demo/render_model.py 的渲染契约 (1-D1: 数据源清单声明在模型里, 连接按本机环境渲染)。"""
import importlib.util
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location("render_model", ROOT / "demo/render_model.py")


def load(monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    module = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(module)
    return module


def test_missing_token_is_collected():
    module, missing = load(None, {}), set()
    assert module.resolve("{{PG_HOST}}", missing) == "{{PG_HOST}}"
    assert missing == {"PG_HOST"}


def test_render_int_casts_and_filters_grants(tmp_path, monkeypatch):
    src = tmp_path / "model.json"
    src.write_text(json.dumps({
        "datasources": [
            {"code": "erp", "conn": {"host": "{{PG_HOST}}", "port": "{{PG_PORT}}", "database": "{{ERP_DB}}"},
             "password_env": "RO_PASSWORD"},
            {"code": "srm", "conn": {"host": "{{ZZ_HOST}}", "port": "{{ZZ_KES_PORT}}"},
             "password_env": "ZZ_KES_PASSWORD"},
        ],
        "security": {"datasource_grants": {"admin": ["erp", "srm"], "modeler": ["erp"]}},
    }, ensure_ascii=False), encoding="utf-8")
    module = load(monkeypatch, {"PG_HOST": "127.0.0.1", "PG_PORT": "55432", "ERP_DB": "demo_erp", "RO_PASSWORD": "x"})
    out = tmp_path / "run/model.json"
    monkeypatch.setattr(sys, "argv", ["render_model.py", "--in", str(src), "--out", str(out), "--only", "erp"])
    assert module.main() == 0

    model = json.loads(out.read_text(encoding="utf-8"))
    assert model["datasources"][0]["conn"] == {"host": "127.0.0.1", "port": 55432, "database": "demo_erp"}
    assert [d["code"] for d in model["datasources"]] == ["erp"]
    assert model["security"]["datasource_grants"] == {"admin": ["erp"], "modeler": ["erp"]}


def test_missing_password_env_warns(tmp_path, monkeypatch, capsys):
    src = tmp_path / "model.json"
    src.write_text(json.dumps({"datasources": [{"code": "erp", "conn": {"host": "{{PG_HOST}}"},
                                                 "password_env": "RO_PASSWORD"}]}), encoding="utf-8")
    module = load(monkeypatch, {"PG_HOST": "127.0.0.1"})
    monkeypatch.delenv("RO_PASSWORD", raising=False)
    monkeypatch.setattr(sys, "argv", ["render_model.py", "--in", str(src), "--out", str(tmp_path / "o.json")])
    assert module.main() == 0
    assert "RO_PASSWORD" in capsys.readouterr().err


def test_missing_variable_fails_loudly(tmp_path, monkeypatch):
    src = tmp_path / "model.json"
    src.write_text(json.dumps({"datasources": [{"code": "erp", "conn": {"host": "{{PG_HOST}}"}}]}), encoding="utf-8")
    module = load(monkeypatch, {})
    monkeypatch.delenv("PG_HOST", raising=False)
    out = tmp_path / "o.json"
    monkeypatch.setattr(sys, "argv", ["render_model.py", "--in", str(src), "--out", str(out)])
    assert module.main() == 2
    assert not out.exists()                     # 绝不把 {{VAR}} 写进渲染结果
