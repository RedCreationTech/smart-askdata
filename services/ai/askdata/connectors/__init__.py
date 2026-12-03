"""连接器注册表。

内置五类源直接注册；扩展连接器可通过 Python entry point ``askdata.connectors`` 或
``ASKDATA_CONNECTOR_MODULES=vendor.pkg1,vendor.pkg2`` 安装，无需修改本文件。
"""
from __future__ import annotations

import importlib
import importlib.metadata
import os
from typing import Optional

from askdata.connectors.base import ConnectorSpec
from askdata.connectors import dameng, kingbase, mysql, neo4j, postgresql, sqlite

SPECS: dict[str, ConnectorSpec] = {
    s.type: s for s in (postgresql.spec, mysql.spec, dameng.spec, kingbase.spec, neo4j.spec, sqlite.spec)
}


def register(spec: ConnectorSpec, *, replace: bool = False) -> None:
    if not isinstance(spec, ConnectorSpec) or not spec.type:
        raise ValueError("连接器插件必须提供 ConnectorSpec")
    if spec.type in SPECS and not replace:
        raise ValueError(f"连接器类型已存在: {spec.type}")
    SPECS[spec.type] = spec


def _plugin_specs(obj):
    if obj is None:
        raise ValueError("连接器插件没有导出 spec / SPECS")
    if isinstance(obj, ConnectorSpec):
        return [obj]
    if callable(obj):
        return _plugin_specs(obj())
    if isinstance(obj, dict):
        return list(obj.values())
    if isinstance(obj, (list, tuple, set)):
        return list(obj)
    spec = getattr(obj, "spec", None)
    specs = getattr(obj, "SPECS", None)
    return _plugin_specs(spec if spec is not None else specs)


def load_plugins() -> list[str]:
    """发现并注册第三方连接器；错误显式抛出，避免插件缺失时静默降级。"""
    loaded = []
    eps = importlib.metadata.entry_points()
    for ep in (eps.select(group="askdata.connectors") if hasattr(eps, "select")
               else eps.get("askdata.connectors", [])):
        for spec in _plugin_specs(ep.load()):
            register(spec)
            loaded.append(spec.type)
    for name in filter(None, (x.strip() for x in os.environ.get("ASKDATA_CONNECTOR_MODULES", "").split(","))):
        for spec in _plugin_specs(importlib.import_module(name)):
            register(spec)
            loaded.append(spec.type)
    return loaded


LOADED_PLUGINS = load_plugins()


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
