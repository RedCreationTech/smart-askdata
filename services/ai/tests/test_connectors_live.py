"""连接器真实环境集成测试: 默认跳过, 设置环境变量后才运行。

  ASKDATA_NEO4J_URI=bolt://127.0.0.1:7687 ASKDATA_NEO4J_USER=neo4j ASKDATA_NEO4J_PASSWORD=... \
    PYTHONPATH=. python -m pytest tests/test_connectors_live.py -q

达梦/金仓的真实库测试按同样方式补充 (ASKDATA_DAMENG_HOST / ASKDATA_KINGBASE_HOST)。
"""
import os

import pytest

from askdata import connectors, datasource as ds
from askdata.compiler.execute import Connections

NEO4J = os.environ.get("ASKDATA_NEO4J_URI")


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

    spec = connectors.get("neo4j")
    conn = spec.opener(cfg, 10000)
    with conn.cursor() as cur:
        cur.execute("MERGE (a:ZZTest {k:'a'}) MERGE (b:ZZTest {k:'b'}) MERGE (a)-[:ZZRel {w:1}]->(b)")
    conn.close()

    tables = {t["name"]: t for t in ds.introspect(conns, "g")["tables"]}
    assert tables["ZZTest"]["type"] == "node_label"
    assert {c["name"] for c in tables["ZZTest"]["columns"]} == {"k"}
    assert tables[":ZZRel"]["type"] == "relationship"

    s = ds.sample(conns, "g", schema="graph", table="ZZTest", limit=10)
    assert s["columns"] == ["k"] and len(s["rows"]) >= 2
