"""验收数据源账号或目标不同，不能因连接成功而被误认为正确。"""
import importlib.util
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[3] / "tools/local/seed_sources.py"
spec = importlib.util.spec_from_file_location("seed_sources_identity", SCRIPT)
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)


def test_identity_check_rejects_admin_when_readonly_is_expected():
    wanted = {"type": "dameng", "conn": {"host": "127.0.0.1", "port": 15236,
                                         "database": "SYSDBA", "user": "askdata_ro"}}
    actual = {"type": "dameng", "conn": {**wanted["conn"], "user": "SYSDBA"}}
    assert seed.config_mismatch(actual, wanted) == ["user"]
    assert seed.config_mismatch({"type": "dameng", "conn": dict(wanted["conn"])}, wanted) == []
