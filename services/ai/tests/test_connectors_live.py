"""连接器真实环境集成测试: 默认跳过, 设置环境变量后才运行。

  ASKDATA_DATASOURCES='{"zz_pg": {...}, "zz_dm": {...}}' \
    PYTHONPATH=. python -m pytest tests/test_connectors_live.py -q

  或单独验证 Neo4j:
  ASKDATA_NEO4J_URI=bolt://127.0.0.1:7687 ASKDATA_NEO4J_PASSWORD=... python -m pytest ...

覆盖指标 1 的三个动作: 连接测试 (版本/只读判定) → 元数据采集 (表/列/主键/画像) → 数据预览。
"""
import json
import os
import uuid

import pytest

from askdata import connectors, datasource as ds
from askdata.compiler.execute import Connections
from askdata.ddl import apply as ddl_apply, compile as dd, ir

DS = json.loads(os.environ.get("ASKDATA_DATASOURCES", "{}"))
SQL_CODES = [c for c, cfg in sorted(DS.items()) if cfg.get("type") in ("postgresql", "mysql", "dameng", "kingbase")]
NEO4J = os.environ.get("ASKDATA_NEO4J_URI")
SAMPLE_COLS = ["id", "name", "amount", "created_at"]
SAMPLE_ROWS = [[1, "甲", 1.5, "2026-10-26 08:00:00"], [2, "乙", 2.5, "2026-10-26 09:00:00"]]


def _drop(conns, cfg, table):
    conn = connectors.get(cfg["type"]).opener(cfg, 15000, writable=True)
    try:
        with conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {dd.quote(table, cfg['type'])}")
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("code", SQL_CODES)
def test_sql_live_connection_introspect_sample(code):
    cfg = DS[code]
    conns = Connections(config=DS)

    t = ds.test_connection(conns, cfg)
    assert t["ok"], t
    assert t["version"]
    assert "readonly" in t

    table = f"zz_meta_{uuid.uuid4().hex[:8]}"
    ddl_apply.run(conns, code, ir.from_sample(SAMPLE_COLS, SAMPLE_ROWS, table, pk="id"), confirm=True, dry_run=False)
    q = cfg["type"]
    conn = connectors.get(q).opener(cfg, 15000, writable=True)
    with conn.cursor() as cur:
        cur.execute(f"INSERT INTO {dd.quote(table, q)} ({dd.quote('id', q)}, {dd.quote('name', q)},"
                    f" {dd.quote('amount', q)}, {dd.quote('created_at', q)})"
                    f" VALUES (1, '甲', 1.5, '2026-10-26 08:00:00'), (2, '乙', 2.5, '2026-10-26 09:00:00')")
    conn.commit()
    conn.close()
    try:
        meta = ds.introspect(conns, code)
        json.dumps(meta, ensure_ascii=False)          # API 响应必须可序列化 (达梦 NUMBER 会返回 Decimal)
        found = next((x for x in meta["tables"] if x["name"].lower() == table.lower()), None)
        assert found, [x["name"] for x in meta["tables"]][:10]
        cols = {c["name"].lower(): c for c in found["columns"]}
        assert {"id", "name", "amount", "created_at"} <= set(cols)
        assert cols["id"]["is_pk"] is True
        assert cols["name"]["profile"]["samples"][:1] == ["甲"]

        s = ds.sample(conns, code, schema=found["schema"], table=found["name"], limit=5)
        assert s["columns"][:2] == ["id", "name"]
        assert len(s["rows"]) == 2
    finally:
        _drop(conns, cfg, table)


@pytest.mark.skipif(not NEO4J, reason="未设置 ASKDATA_NEO4J_URI")
def test_neo4j_live_connection_introspect_sample():
    from urllib.parse import urlparse

    u = urlparse(NEO4J)
    cfg = {"type": "neo4j", "host": u.hostname, "port": u.port or 7687,
           "user": os.environ.get("ASKDATA_NEO4J_USER", "neo4j"),
           "password": os.environ.get("ASKDATA_NEO4J_PASSWORD", "")}
    conns = Connections(config={"g": cfg})

    out = ds.test_connection(conns, cfg)
    assert out["ok"], out
    assert "Neo4j" in out["version"]

    conn = connectors.get("neo4j").opener(cfg, 10000)
    with conn.cursor() as cur:
        cur.execute("MERGE (a:ZZTest {k:'a'}) MERGE (b:ZZTest {k:'b'}) MERGE (a)-[:ZZRel {w:1}]->(b)")
    try:
        tables = {t["name"]: t for t in ds.introspect(conns, "g")["tables"]}
        assert tables["ZZTest"]["type"] == "node_label"
        # 采集结果在属性之外固定投影 node_id / labels 两列 (便于图内定位节点、展示多标签)
        assert {"k", "node_id", "labels"} <= {c["name"] for c in tables["ZZTest"]["columns"]}
        assert tables["edge_ZZRel"]["type"] == "relationship"
        assert {"rel_id", "start_id", "end_id"} <= {c["name"] for c in tables["edge_ZZRel"]["columns"]}

        s = ds.sample(conns, "g", schema="graph", table="ZZTest", limit=10)
        assert {"k", "node_id", "labels"} <= set(s["columns"]) and len(s["rows"]) >= 2
    finally:
        with conn.cursor() as cur:
            cur.execute("MATCH (n:ZZTest) DETACH DELETE n")
        conn.close()
