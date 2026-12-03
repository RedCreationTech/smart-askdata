import sqlite3

from askdata import profiling


class FakeConnections:
    def __init__(self, conn):
        self.conn = conn

    def resolve(self, code):
        return {"type": "mysql"} if code == "demo" else None

    def connect(self, code, timeout_ms):
        return self.conn


def test_profile_uses_full_table_aggregates():
    conn = sqlite3.connect(":memory:")
    conn.execute('create table "orders"(id integer, region text, amount real)')
    conn.executemany('insert into "orders" values (?, ?, ?)', [
        (1, "华东", 10.0),
        (2, "华东", 20.0),
        (3, None, 20.0),
    ])
    conn.commit()
    out = profiling.profile(
        FakeConnections(conn), "demo", None, "orders",
        [{"name": "id", "type": "integer"},
         {"name": "region", "type": "varchar"},
         {"name": "amount", "type": "numeric"}],
    )
    assert out["scope"] == "full_table"
    assert out["row_count"] == 3
    region = next(x for x in out["columns"] if x["name"] == "region")
    assert region["null_count"] == 1
    assert region["distinct_count"] == 1
    amount = next(x for x in out["columns"] if x["name"] == "amount")
    assert amount["min"] == 10.0
    assert amount["max"] == 20.0
    ids = next(x for x in out["columns"] if x["name"] == "id")
    assert ids["top_values"] == [{"value": i, "count": 1} for i in (1, 2, 3)]


def test_dameng_lob_keeps_null_count_without_claiming_distinct_values():
    class DamengConnections(FakeConnections):
        def resolve(self, code):
            return {"type": "dameng"}

    conn = sqlite3.connect(":memory:")
    conn.execute('create table "records" (payload text)')
    conn.executemany('insert into "records" values (?)', [("a",), (None,)])
    out = profiling.profile(DamengConnections(conn), "demo", None, "records",
                            [{"name": "payload", "type": "TEXT"}])
    column = out["columns"][0]
    assert column["null_count"] == 1
    assert column["distinct_count"] is None
    assert "不支持" in column["warning"]


def test_postgres_profile_keeps_snapshot_during_concurrent_commit():
    import os
    import uuid

    import psycopg2
    from psycopg2.extensions import cursor
    import pytest

    dsn = os.getenv("TEST_PROFILE_PG_DSN")
    if not dsn:
        pytest.skip("需要可写的隔离 PostgreSQL 测试库")
    table = "test_profile_" + uuid.uuid4().hex
    writer = psycopg2.connect(dsn)
    writer.autocommit = True

    class WriteAfterCount(cursor):
        def execute(self, sql, *args):
            result = super().execute(sql, *args)
            if sql.startswith("SELECT COUNT(*) FROM "):
                with writer.cursor() as other:
                    other.execute(f'INSERT INTO "{table}" VALUES (NULL)')
            return result

    class PgConnections(FakeConnections):
        def resolve(self, code):
            return {"type": "postgresql"}

    try:
        with writer.cursor() as cur:
            cur.execute(f'CREATE TABLE "{table}" (n integer)')
            cur.execute(f'INSERT INTO "{table}" VALUES (2),(1)')
        reader = psycopg2.connect(dsn, cursor_factory=WriteAfterCount)
        profile = profiling.profile(PgConnections(reader), "demo", None, table, [{"name": "n", "type": "integer"}])
        assert profile["row_count"] == 2
        column = profile["columns"][0]
        assert column["null_count"] == 0
        assert column["distinct_ratio"] == 1
        assert column["top_values"] == [{"value": 1, "count": 1}, {"value": 2, "count": 1}]
        with writer.cursor() as cur:
            cur.execute(f'SELECT count(*) FROM "{table}"')
            assert cur.fetchone() == (3,)
    finally:
        with writer.cursor() as cur:
            cur.execute(f'DROP TABLE IF EXISTS "{table}"')
        writer.close()
