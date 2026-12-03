"""Full-table data profiling used by the governance acceptance flow."""
from __future__ import annotations

import datetime as dt
import decimal
import os
import time
from typing import Any, Optional

from askdata import connectors
from askdata.compiler.execute import ExecutionError


def _q(name: str, dialect: str) -> str:
    quote = "`" if dialect == "mysql" else '"'
    return quote + str(name).replace(quote, quote * 2) + quote


def _table(schema: Optional[str], table: str, dialect: str) -> str:
    return ".".join(_q(x, dialect) for x in (schema, table) if x)


def _norm(value: Any) -> Any:
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", "replace")
    return value


def _comparable(data_type: str) -> bool:
    t = (data_type or "").lower()
    return any(x in t for x in (
        "int", "number", "numeric", "decimal", "float", "double", "real",
        "date", "time", "timestamp", "char", "text", "varchar",
    ))


def profile(conns, code: str, schema: Optional[str], table: str, columns: list[dict],
            timeout_ms: int = 120000, top_n: int = 5) -> dict:
    cfg = conns.resolve(code)
    if cfg is None:
        raise ExecutionError("datasource.not_configured", f"数据源 {code} 未配置")
    spec = connectors.get(cfg.get("type", "postgresql"))
    if spec is None or spec.kind != "sql":
        raise ExecutionError("datasource.unsupported", f"数据源 {code} 不支持关系表统计")
    if not table or not columns:
        raise ExecutionError("profile.input", "统计需要表名与字段清单")
    if len(columns) > 100:
        raise ExecutionError("profile.too_many_columns", "单次最多统计 100 个字段")
    dialect = "mysql" if cfg.get("type") == "mysql" else "ansi"
    relation = _table(schema, table, dialect)
    t0 = time.monotonic()
    conn = conns.connect(code, max(1000, min(int(timeout_ms), 300000)))
    try:
        pg_snapshot = cfg.get("type", "postgresql") == "postgresql"
        if pg_snapshot:
            conn.set_session(isolation_level="REPEATABLE READ", readonly=True)
        cur = conn.cursor()
        try:
            started_ns = time.monotonic_ns()
            cur.execute(f"SELECT COUNT(*) FROM {relation}")
            total = int(cur.fetchone()[0])
            results = []
            for column in columns:
                name = str(column.get("name") or "")
                data_type = str(column.get("type") or "")
                ident = _q(name, dialect)
                is_dm_lob = cfg.get("type") == "dameng" and any(
                    kind in data_type.lower() for kind in ("clob", "blob", "text"))
                if is_dm_lob:
                    # 达梦不支持对 LOB 做 DISTINCT/GROUP BY；只给可验证的空值统计。
                    cur.execute(f"SELECT SUM(CASE WHEN {ident} IS NULL THEN 1 ELSE 0 END) FROM {relation}")
                    null_count = int(cur.fetchone()[0] or 0)
                    results.append({"name": name, "type": data_type, "null_count": null_count,
                                    "null_ratio": (null_count / total) if total else 0.0,
                                    "distinct_count": None, "distinct_ratio": None, "min": None, "max": None,
                                    "top_values": [], "warning": "达梦 LOB 字段不支持去重与分布统计"})
                    continue
                bounds = f", MIN({ident}), MAX({ident})" if _comparable(data_type) else ""
                cur.execute(
                    f"SELECT SUM(CASE WHEN {ident} IS NULL THEN 1 ELSE 0 END), "
                    f"COUNT(DISTINCT {ident}){bounds} FROM {relation}"
                )
                row = cur.fetchone()
                null_count = int(row[0] or 0)
                distinct_count = int(row[1] or 0)
                top_values = []
                try:
                    cap = (f"LIMIT {int(top_n)}" if pg_snapshot or dialect == "mysql" else
                           f"FETCH FIRST {int(top_n)} ROWS ONLY")
                    cur.execute(f"SELECT {ident}, COUNT(*) FROM {relation} "
                                f"WHERE {ident} IS NOT NULL GROUP BY {ident} "
                                f"ORDER BY 2 DESC, 1 ASC {cap}")
                    top_values = [{"value": _norm(v), "count": int(n)} for v, n in cur.fetchall()]
                except Exception:  # Some large-object or vendor-specific types cannot GROUP BY.
                    if pg_snapshot:
                        raise
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                results.append({
                    "name": name,
                    "type": data_type,
                    "null_count": null_count,
                    "null_ratio": (null_count / total) if total else 0.0,
                    "distinct_count": distinct_count,
                    "distinct_ratio": (distinct_count / total) if total else 0.0,
                    "min": _norm(row[2]) if len(row) > 2 else None,
                    "max": _norm(row[3]) if len(row) > 3 else None,
                    "top_values": top_values,
                })
            finished_ns = time.monotonic_ns()
        finally:
            cur.close()
        return {
            "datasource": code,
            "schema": schema,
            "table": table,
            **({"execution_ns": [started_ns, finished_ns]} if os.getenv("ASKDATA_BENCH_TIMINGS") == "1" else {}),
            "scope": "full_table",
            "row_count": total,
            "column_count": len(results),
            "columns": results,
            "elapsed_ms": int((time.monotonic() - t0) * 1000),
        }
    finally:
        conn.close()
