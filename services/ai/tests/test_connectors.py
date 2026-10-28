"""连接器注册表与框架冒烟测试 (智治引擎 M1)。不依赖真实数据库。"""
import pytest

from askdata import connectors
from askdata.compiler.execute import Connections, ExecutionError


def test_registry_has_six_types():
    assert set(connectors.types()) >= {"postgresql", "mysql", "dameng", "kingbase", "neo4j", "sqlite"}


def test_sqlite_added_without_touching_query_chain():
    """1-D2: 新增一种数据源只登记一个 ConnectorSpec, 问数方言集合不受影响。"""
    assert set(connectors.query_dialects()) == {"postgresql", "mysql"}
    spec = connectors.get("sqlite")
    assert (spec.kind, spec.dialect, spec.queryable, spec.default_port) == ("sql", "sqlite", False, 0)
    assert spec.opener and spec.probe and spec.introspector and spec.sampler


def test_sqlite_probe_introspect_sample(tmp_path):
    import sqlite3

    db = tmp_path / "demo.db"
    raw = sqlite3.connect(db)
    raw.executescript(
        "CREATE TABLE dept (id integer primary key, name text);"
        "CREATE TABLE staff (staff_no text primary key, staff_name text not null, dept_id integer);"
        "CREATE TABLE attendance (id integer primary key, staff_no text);"
        "INSERT INTO dept VALUES (1, '研发');")
    raw.commit()
    raw.close()

    cfg = {"database": str(db)}
    conn = connectors.get("sqlite").opener(cfg, 5000)
    try:
        version, readonly, detail = connectors.get("sqlite").probe(conn, cfg)
        assert version.startswith("SQLite") and readonly is True and "3 张表" in detail

        tables = {t["name"]: t for t in connectors.get("sqlite").introspector(conn, cfg, True)}
        assert set(tables) == {"dept", "staff", "attendance"}
        cols = {c["name"]: c for c in tables["staff"]["columns"]}
        assert cols["staff_no"]["is_pk"] is True and cols["staff_name"]["nullable"] is False
        assert tables["staff"]["row_estimate"] == 0
        # SQLite 靶库普遍不声明外键, 与另外四种库同一套命名推断 (staff_no → staff.staff_no)
        assert {c["name"]: c["fk_ref"] for c in tables["attendance"]["columns"]}["staff_no"] == "main.staff.staff_no"
        assert tables["attendance"]["columns"][-1]["profile"]["fk_source"] == "inferred"

        out = connectors.get("sqlite").sampler(conn, cfg, "main", "staff", 3)
        assert out["columns"] == ["staff_no", "staff_name", "dept_id"] and out["rows"] == []
        assert out["sql"] == 'SELECT * FROM "staff" LIMIT 3'

        with pytest.raises(sqlite3.OperationalError):   # mode=ro: 写入被数据库本身拒绝
            conn.cursor().execute("INSERT INTO dept VALUES (2, '市场')")
    finally:
        conn.close()


def test_sqlite_missing_file_reports_path():
    with pytest.raises(ExecutionError) as e:
        connectors.get("sqlite").opener({"database": "/no/such/demo.db"}, 1000)
    assert e.value.code == "datasource.file_missing"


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
