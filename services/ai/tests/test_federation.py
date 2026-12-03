import duckdb
import pytest

from askdata.federation import sql as fsql
from askdata.federation.engine import _secure_mapping


def test_pagination_sorts_before_limit_and_keeps_identifiers_quoted():
    con = duckdb.connect(":memory:")
    try:
        con.execute('CREATE TABLE records (id INTEGER, "odd\"\"name" INTEGER)')
        con.execute('INSERT INTO records VALUES (1, 10), (2, 20), (3, 30), (4, 40)')
        sql = fsql.wrap_limit('SELECT id, "odd\"\"name" FROM records', 2, 1, 'odd"name', "desc")
        assert con.execute(sql).fetchall() == [(3, 30), (2, 20), (1, 10)]
        with pytest.raises(fsql.FederationError) as error:
            fsql.wrap_limit("SELECT id FROM records", 2, 1)
        assert error.value.code == "federation.sort_required"
        with pytest.raises(fsql.FederationError):
            fsql.wrap_limit("SELECT id FROM records", 2, 0, "id", "desc; DROP TABLE records")
        assert con.execute("SELECT count(*) FROM records").fetchone()[0] == 4
    finally:
        con.close()


def test_federation_sql_rejects_unqualified_tables_and_writes():
    with pytest.raises(fsql.FederationError) as exc:
        fsql.parse("select * from orders")
    assert exc.value.code == "federation.source_prefix"

    with pytest.raises(fsql.FederationError) as exc:
        fsql.parse("delete from erp.public.orders")
    assert exc.value.code in {"federation.sql_select", "federation.sql_forbidden"}


def test_secure_mapping_enforces_rows_masks_and_denied_columns():
    con = duckdb.connect(":memory:")
    try:
        con.execute("create table raw_orders(id integer, region varchar, customer varchar, secret varchar)")
        con.execute("insert into raw_orders values (1, '华东', '张三', 'A'), (2, '华南', '李四', 'B')")
        mapping, applied = _secure_mapping(
            con,
            {("erp", "public", "orders"): "raw_orders"},
            [
                {"kind": "row", "source": "erp", "schema": "public", "table": "orders",
                 "column": "region", "values": ["华东"]},
                {"kind": "column", "source": "erp", "schema": "public", "table": "orders",
                 "column": "customer", "mode": "mask"},
                {"kind": "column", "source": "erp", "schema": "public", "table": "orders",
                 "column": "secret", "mode": "deny"},
            ],
        )
        secured = mapping[("erp", "public", "orders")]
        assert con.execute(f'select * from "{secured}"').fetchall() == [(1, "华东", "***")]
        assert [r[0] for r in con.execute(f'describe "{secured}"').fetchall()] == ["id", "region", "customer"]
        assert applied == [{"source": "erp", "schema": "public", "table": "orders",
                            "row_filters": 1, "masked": ["customer"], "denied": ["secret"]}]
    finally:
        con.close()


def test_secure_mapping_fails_closed_when_policy_column_is_missing():
    con = duckdb.connect(":memory:")
    try:
        con.execute("create table raw_orders(id integer)")
        with pytest.raises(fsql.FederationError) as exc:
            _secure_mapping(
                con,
                {("erp", None, "orders"): "raw_orders"},
                [{"kind": "row", "source": "erp", "table": "orders",
                  "column": "region", "values": ["华东"]}],
            )
        assert exc.value.code == "federation.policy_column_missing"
    finally:
        con.close()


def test_secure_mapping_fails_closed_when_required_row_policy_table_is_absent():
    con = duckdb.connect(":memory:")
    try:
        con.execute("create table raw_orders(id integer)")
        with pytest.raises(fsql.FederationError) as exc:
            _secure_mapping(
                con,
                {("erp", "public", "orders"): "raw_orders"},
                [{"kind": "row", "source": "erp", "schema": "public", "table": "region",
                  "column": "region_name", "values": ["华东"], "ref": "dim.region"}],
            )
        assert exc.value.code == "federation.policy_unresolved"
    finally:
        con.close()


def test_timeout_covers_source_attachment_and_does_not_fallback(monkeypatch):
    import time
    from askdata.compiler.execute import Connections
    from askdata.federation import engine

    def slow_attach(*_args):
        time.sleep(0.7)
        raise RuntimeError("source unavailable")

    def unexpected_fallback(*_args):
        raise AssertionError("超时后不能继续抽取")

    monkeypatch.setattr(engine, "_attach", slow_attach)
    monkeypatch.setattr(engine, "_materialize", unexpected_fallback)
    with pytest.raises(fsql.FederationError) as exc:
        engine.query(Connections(config={"erp": {"type": "postgresql"}}),
                     "select * from erp.public.orders", ["erp"], timeout_ms=500)
    assert exc.value.code == "federation.timeout"
