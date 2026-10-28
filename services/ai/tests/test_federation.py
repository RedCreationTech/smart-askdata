import duckdb
import pytest

from askdata.federation import sql as fsql
from askdata.federation.engine import _secure_mapping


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
