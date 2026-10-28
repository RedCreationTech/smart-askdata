import sqlite3

from askdata import profiling


class FakeConnections:
    def __init__(self, conn):
        self.conn = conn

    def resolve(self, code):
        return {"type": "postgresql"} if code == "demo" else None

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
