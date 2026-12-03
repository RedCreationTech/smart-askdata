"""数据源连接器框架: 每种数据源注册一个 ConnectorSpec, 入口按注册表分发, 不再散落 if-else。

约定 (DB-API 兼容的连接对象):
  opener(cfg, timeout_ms) -> conn            打开连接 (SQL 类必须尽力设为只读)
  probe(conn, cfg) -> (version, readonly, detail)   连接测试用的版本探测 + 只读检查
  introspector(conn, cfg, profile) -> [table...]    元数据采集 (表/列/PK/FK/画像)
  sampler(conn, cfg, schema, table, limit, offset=0, order_by=None) -> {columns, rows, sql}   数据预览

kind="graph" 的数据源 (Neo4j) 的 "表" 是节点标签 / 关系类型的投影, schema 固定为 "graph"。
queryable=True 才允许进入 自然语言→SQL 问数链路。
kind="sql" 与 kind="graph" 的数据源都能进入跨源联邦 (指标4): 关系源直连下推, 图源抽取为投影表。
"""
from __future__ import annotations

import datetime as dt
import decimal
from dataclasses import dataclass
from typing import Any, Callable, Optional

PROFILE_ROWS = 200


def json_value(v: Any) -> Any:
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray, memoryview)):
        return None
    return v


def profile_column(values: list) -> dict:
    """基于前 PROFILE_ROWS 行的轻量画像: 空值率、样本内去重数、样例值、最小/最大值。"""
    n = len(values)
    non_null = [json_value(v) for v in values if v is not None]
    distinct = list(dict.fromkeys(str(v) for v in non_null))
    out = {"sampled": n, "null_ratio": round(1 - len(non_null) / n, 3) if n else None,
           "distinct_in_sample": len(distinct), "samples": distinct[:5]}
    comparable = [v for v in non_null if isinstance(v, (int, float, str)) and not isinstance(v, bool)]
    if comparable and all(isinstance(v, (int, float)) for v in comparable):
        out["min"], out["max"] = min(comparable), max(comparable)
    elif comparable and all(isinstance(v, str) and len(v) >= 10 and v[4] == "-" for v in comparable):
        out["min"], out["max"] = min(comparable), max(comparable)
    return out


def err(e: Exception) -> str:
    s = str(e).strip().splitlines()
    return s[0][:300] if s else type(e).__name__


def infer_fks(tables: dict) -> None:
    """没有声明外键时按命名推断: 列名与另一张表的单列主键同名 (如 order_id → sales_order.order_id)。"""
    pk_owner: dict[str, list] = {}
    for tb in tables.values():
        pks = [c for c in tb["columns"] if c["is_pk"]]
        if len(pks) == 1:
            pk_owner.setdefault(pks[0]["name"], []).append(tb)
    for tb in tables.values():
        for c in tb["columns"]:
            if c["fk_ref"] or c["is_pk"] and len([x for x in tb["columns"] if x["is_pk"]]) == 1:
                continue
            owners = [o for o in pk_owner.get(c["name"], []) if o is not tb]
            if len(owners) == 1 and c["name"].endswith(("_id", "_no", "_code")):
                o = owners[0]
                c["fk_ref"] = f"{o['schema']}.{o['name']}.{c['name']}"
                c["fk_source"] = "inferred"


def apply_fk_keys(tables: dict, keys: list, with_pk_kind: bool = True) -> None:
    """把 (kind, schema, table, column, ref_schema, ref_table, ref_column) 行写入列的 is_pk/fk_ref。"""
    by_col = {(t["schema"], t["name"], c["name"]): c for t in tables.values() for c in t["columns"]}
    for kind, s, t, c, fs, ft, fc in keys:
        col = by_col.get((s, t, c))
        if not col:
            continue
        if kind == "p" and with_pk_kind:
            col["is_pk"] = True
        elif ft and kind != "p":
            col["fk_ref"] = f"{fs}.{ft}.{fc}"
            col["fk_source"] = "declared"


def make_sql_sampler(dialect: str, schema_prefix: bool):
    """SQL 预览按全部主键稳定排序；无主键时只提供第一页。"""
    def sampler(conn, cfg: dict, schema: Optional[str], table: str, limit: int,
                offset: int = 0, order_by: Optional[list[str]] = None) -> dict:
        from sqlglot import exp

        from askdata.compiler import guard
        from askdata.compiler.execute import ExecutionError

        limit = max(1, min(int(limit), 100))
        offset = max(0, min(int(offset), 1_000_000))
        order_by = order_by or []
        if offset and not order_by:
            raise ExecutionError("sample.unstable_pagination", "该表没有可用主键，无法稳定翻页")
        tbl = exp.table_(table, db=schema if (schema_prefix and schema) else None, quoted=True)
        query = exp.select("*").from_(tbl)
        if order_by:
            query = query.order_by(*(exp.column(column, quoted=True) for column in order_by))
        if offset:
            query = query.offset(offset)
        sql = query.limit(limit + 1 if order_by else limit).sql(dialect)
        guard.check(sql, dialect, guard.GuardContext(allowed_tables={table.lower()}, injected=[], max_limit=100))
        with conn.cursor() as cur:
            cur.execute(sql)
            names = [d[0] for d in cur.description]
            rows = [[json_value(v) for v in r] for r in cur.fetchall()]
        return {"columns": names, "rows": rows[:limit], "sql": sql, "offset": offset, "limit": limit,
                "sort_keys": order_by, "pageable": bool(order_by), "has_more": bool(order_by) and len(rows) > limit}
    return sampler


def missing_driver_error(type_name: str, module: str, hint: str):
    from askdata.compiler.execute import ExecutionError

    def _open(cfg, timeout_ms):
        try:
            __import__(module)
        except ImportError:
            raise ExecutionError("driver.missing", f"{type_name} 驱动 {module} 未安装: {hint}") from None
        raise NotImplementedError

    return _open


@dataclass(frozen=True)
class ConnectorSpec:
    type: str
    label: str
    default_port: int
    kind: str = "sql"                       # sql | graph
    dialect: Optional[str] = None           # sqlglot 方言名 (生成预览/画像 SQL 用)
    queryable: bool = False                 # 是否可进入问数 (NL→SQL) 链路
    opener: Optional[Callable] = None       # (cfg, timeout_ms) -> conn
    probe: Optional[Callable] = None        # (conn, cfg) -> (version, readonly, detail)
    introspector: Optional[Callable] = None # (conn, cfg, profile) -> [table...]
    sampler: Optional[Callable] = None      # (conn, cfg, schema, table, limit) -> dict
