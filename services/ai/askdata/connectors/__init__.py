"""连接器注册表: 数据源类型 → ConnectorSpec。新增数据源 = 新建一个模块并在此登记。"""
from __future__ import annotations

from typing import Optional

from askdata.connectors.base import ConnectorSpec
from askdata.connectors import dameng, kingbase, mysql, neo4j, postgresql, sqlite

SPECS: dict[str, ConnectorSpec] = {
    s.type: s for s in (postgresql.spec, mysql.spec, dameng.spec, kingbase.spec, neo4j.spec, sqlite.spec)
}


def get(type_name: Optional[str]) -> Optional[ConnectorSpec]:
    return SPECS.get(type_name or "postgresql")


def types() -> list[str]:
    return sorted(SPECS)


def dialects() -> dict[str, str]:
    """全部有 SQL 方言的类型 → sqlglot 方言名 (元数据画像/预览用)。"""
    return {t: s.dialect for t, s in SPECS.items() if s.dialect}


def query_dialects() -> dict[str, str]:
    """允许进入 自然语言→SQL 问数链路的类型。"""
    return {t: s.dialect for t, s in SPECS.items() if s.queryable and s.dialect}


def catalog() -> list[dict]:
    """给前端/Core 的能力清单。"""
    return [{"type": t, "label": s.label, "default_port": s.default_port, "kind": s.kind,
             "queryable": s.queryable} for t, s in sorted(SPECS.items())]
