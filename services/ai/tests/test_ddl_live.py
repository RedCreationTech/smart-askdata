"""五库建表实跑 (需真实实例): IR → 方言 DDL → 执行 → 元数据回读比对 → 清理。

启用方式:
    ASKDATA_DDL_LIVE=1 \
    ASKDATA_DATASOURCES='{"zz_pg": {...}, ...}' \
    .venv/bin/python -m pytest tests/test_ddl_live.py -q
"""
import json
import os
import time
import uuid

import pytest

from askdata import connectors
from askdata.compiler.execute import Connections
from askdata.ddl import apply as ddl_apply
from askdata.ddl import ir

pytestmark = pytest.mark.skipif(os.environ.get("ASKDATA_DDL_LIVE") != "1", reason="需要真实数据库实例")


@pytest.fixture(scope="module")
def conns():
    return Connections(json.loads(os.environ["ASKDATA_DATASOURCES"]))


def _table(prefix: str) -> str:
    return f"zz_{prefix}_{uuid.uuid4().hex[:8]}"


def _cleanup(conns, code, cfg, table, kind="table"):
    # 达梦走 Core 的受限 JDBC 通道；该通道刻意只允许 CREATE/INDEX/COMMENT，
    # 不能为了测试清理而放开 DROP。达梦随机验收表由独立运维脚本清理。
    if cfg.get("type") == "dameng":
        return
    opener = connectors.get(cfg.get("type", "postgresql")).opener
    conn = opener(cfg, 15000, writable=True)
    try:
        with conn.cursor() as cur:
            if kind == "table":
                cur.execute(f'DROP TABLE IF EXISTS "{table}"' if cfg.get("type") != "mysql" else f"DROP TABLE IF EXISTS `{table}`")
            elif kind == "mysql":
                cur.execute(f"DROP TABLE IF EXISTS `{table}`")
            else:
                cur.execute(f"DROP CONSTRAINT `uq_{table}_student_id` IF EXISTS")
        conn.commit()
    finally:
        conn.close()


SAMPLE = {"columns": ["id", "name", "score", "created_at", "active"],
          "rows": [[1, "张三", 95.5, "2026-10-26 08:00:00", True],
                   [2, "李四", 88.0, "2026-10-26 09:00:00", False]]}


@pytest.mark.parametrize("code", ["zz_pg", "zz_mysql", "zz_kes"])
def test_sql_roundtrip(conns, code):
    cfg = conns.resolve(code)
    if cfg is None:
        pytest.skip(f"{code} 未配置")
    table = _table(code)
    spec = ir.from_sample(SAMPLE["columns"], SAMPLE["rows"], table)
    try:
        dry = ddl_apply.run(conns, code, spec)
        assert dry["dry_run"] and dry["statements"]
        out = ddl_apply.run(conns, code, spec, confirm=True, dry_run=False)
        assert out["executed"] == len(out["statements"])
        assert out["readback"]["ok"], out["readback"]
        assert [c["name"] for c in out["readback"]["columns"]] == SAMPLE["columns"]
    finally:
        _cleanup(conns, code, cfg, table)


def test_neo4j_roundtrip(conns):
    code = "zz_neo4j"
    cfg = conns.resolve(code)
    if cfg is None:
        pytest.skip("zz_neo4j 未配置")
    table = _table("graph")
    cols = ["student_id", "name", "score", "created_at"]
    spec = ir.from_sample(cols, [r[:4] for r in SAMPLE["rows"]], table)
    try:
        out = ddl_apply.run(conns, code, spec, confirm=True, dry_run=False)
        assert out["readback"]["ok"], out["readback"]
        assert out["readback"]["constraints"] == [f"uq_{table}_student_id"]
    finally:
        _cleanup(conns, code, cfg, table, kind="constraint")


def test_neo4j_relationship_index_roundtrip(conns):
    code = "zz_neo4j"
    cfg = conns.resolve(code)
    if cfg is None:
        pytest.skip("zz_neo4j 未配置")
    table = _table("graph_rel")
    rel_type = f"REL_{uuid.uuid4().hex[:8]}"
    spec = ir.parse({"table": table, "columns": [{"name": "id", "type": "integer", "pk": True}],
                     "relationships": [{"type": rel_type, "to_label": "target", "properties": ["since"]}]})
    try:
        out = ddl_apply.run(conns, code, spec, confirm=True, dry_run=False)
        assert out["readback"]["ok"], out["readback"]
        assert f"idx_rel_{rel_type}_since" in out["readback"]["found"]
    finally:
        conn = connectors.get("neo4j").opener(cfg, 15000, writable=True)
        try:
            with conn.cursor() as cur:
                cur.execute(f"DROP INDEX `idx_rel_{rel_type}_since` IF EXISTS")
                cur.execute(f"DROP CONSTRAINT `uq_{table}_id` IF EXISTS")
            conn.commit()
        finally:
            conn.close()


def test_dameng_roundtrip(conns):
    code = "zz_dm"
    cfg = conns.resolve(code)
    if cfg is None:
        pytest.skip("zz_dm 未配置")
    table = _table("dm")
    spec = ir.from_sample(SAMPLE["columns"], SAMPLE["rows"], table)
    try:
        out = ddl_apply.run(conns, code, spec, confirm=True, dry_run=False)
        assert out["readback"]["ok"], out["readback"]
    finally:
        _cleanup(conns, code, cfg, table)
