"""连接器注册表与框架冒烟测试 (智治引擎 M1)。不依赖真实数据库。"""
import pytest

from askdata import connectors
from askdata.compiler.execute import Connections, ExecutionError


def test_registry_has_five_types():
    assert set(connectors.types()) >= {"postgresql", "mysql", "dameng", "kingbase", "neo4j"}


def test_only_pg_mysql_enter_query_chain():
    assert set(connectors.query_dialects()) == {"postgresql", "mysql"}
    assert connectors.get("kingbase").queryable is False
    assert connectors.get("dameng").queryable is False
    assert connectors.get("neo4j").queryable is False


def test_neo4j_is_graph_connector():
    spec = connectors.get("neo4j")
    assert spec.kind == "graph" and spec.dialect is None
    assert spec.opener and spec.introspector and spec.sampler


def test_catalog_shape():
    cat = {c["type"]: c for c in connectors.catalog()}
    assert cat["dameng"]["default_port"] == 5236
    assert cat["kingbase"]["default_port"] == 54321
    assert cat["neo4j"]["default_port"] == 7687


def test_unknown_type_rejected():
    with pytest.raises(ExecutionError) as e:
        Connections.open({"type": "oracle"}, 1000)
    assert e.value.code == "datasource.unsupported"


def test_dameng_missing_driver_message():
    try:
        import dmPython  # noqa: F401
        pytest.skip("本机已安装 dmPython")
    except ImportError:
        pass
    with pytest.raises(ExecutionError) as e:
        connectors.get("dameng").opener({"host": "localhost", "port": 5236, "user": "SYSDBA"}, 1000)
    assert e.value.code == "driver.missing" and "dmPython" in e.value.message


def test_test_connection_reports_unsupported():
    from askdata import datasource as ds

    out = ds.test_connection(None, {"type": "oracle"})
    assert out["ok"] is False and "不支持" in out["error"]


def test_profile_column_reused():
    from askdata.connectors.base import profile_column

    p = profile_column([1, 2, None, 2])
    assert p["sampled"] == 4 and p["null_ratio"] == 0.25 and p["min"] == 1 and p["max"] == 2


def test_neo4j_ident_escaping():
    from askdata.connectors.neo4j import _ident

    assert _ident("per`s") == "`per``s`"
