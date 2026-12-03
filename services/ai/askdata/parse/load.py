"""解析结果落库 (指标 2-A3): 表名校验 + 参数化 INSERT + 事务 + 回读行数。

只做"写数据", 不执行任意 SQL; 建表走 ddl.apply (同样经过 DDL Guard 与回读校验)。
"""
from __future__ import annotations

import re

from askdata import datasource as ds
from askdata.ddl import apply as ddl_apply
from askdata.ddl import compile as dd
from askdata.ddl import ir as ddl_ir

MAX_ROWS = 50000
CHUNK = 500
NUMERIC_HINTS = ("int", "numeric", "decimal", "number", "float", "double", "real", "serial", "money")
BOOL_HINTS = ("bool", "bit")
TEXT_HINTS = ("char", "text", "clob", "string", "json", "xml", "uuid", "enum", "set")


class LoadError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _coerce(v, data_type: str, target: str):
    if v is None or not isinstance(v, str):
        return v
    s = v.strip()
    t = (data_type or "").lower()
    if s == "":
        return None if not any(h in t for h in TEXT_HINTS) else s
    low = s.lower()
    if any(h in t for h in BOOL_HINTS) or t.startswith("tinyint(1)"):
        if low in ("true", "t", "yes", "y", "是", "1"):
            return True if target in ("postgresql", "kingbase") else 1
        if low in ("false", "f", "no", "n", "否", "0"):
            return False if target in ("postgresql", "kingbase") else 0
    if any(h in t for h in NUMERIC_HINTS):
        try:
            return int(s) if re.fullmatch(r"[+-]?\d+", s) else float(s)
        except ValueError:
            return s
    return s


def _find(conns, code: str, table: str, schema: str | None, timeout_ms: int):
    meta = ds.introspect(conns, code, timeout_ms=timeout_ms, profile=False)
    for t in meta["tables"]:
        if t["name"].lower() == table.lower() and (not schema or str(t["schema"]).lower() == schema.lower()):
            return t
    return None


def load(conns, code: str, table: str, columns: list[str], rows: list[list], schema: str | None = None,
         create: bool = False, timeout_ms: int = 30000) -> dict:
    from askdata import connectors

    cfg = conns.resolve(code)
    if cfg is None:
        raise LoadError("datasource.not_configured", f"数据源 {code} 未配置")
    target = cfg.get("type", "postgresql")
    if target == "neo4j":
        raise LoadError("parse.graph_unsupported", "图数据库不支持按表格写入")
    if not isinstance(columns, list) or not columns:
        raise LoadError("parse.no_columns", "没有字段, 无法写入")
    if not isinstance(rows, list) or not rows:
        raise LoadError("parse.no_rows", "没有数据行, 无法写入")
    if len(rows) > MAX_ROWS:
        raise LoadError("parse.too_many_rows", f"单次最多写入 {MAX_ROWS} 行, 实际 {len(rows)} 行")
    if not ddl_ir.NAME_RE.match(table):
        raise LoadError("parse.invalid_table", f"表名不合法: {table!r}")
    if schema and not ddl_ir.NAME_RE.match(schema):
        raise LoadError("parse.invalid_schema", f"schema 名不合法: {schema!r}")

    names = [ddl_ir.sample_header(c, i)[0] for i, c in enumerate(columns, 1)]
    if len({n.lower() for n in names}) != len(names):
        raise LoadError("parse.duplicate_columns", "多个字段映射到同一目标列，请修改表头后重试")
    found = _find(conns, code, table, schema, timeout_ms)
    if found is None:
        if not create:
            raise LoadError("parse.table_missing", f"目标表 {table} 不存在; 传 create=true 可按解析结果自动建表")
        spec = ddl_ir.from_sample(columns, rows, table, schema)
        ddl_apply.run(conns, code, spec, confirm=True, dry_run=False)
        found = _find(conns, code, table, schema, timeout_ms)
        if found is None:
            raise LoadError("parse.create_failed", f"建表后仍找不到 {table}, 请检查 schema 与权限")

    by_name = {c["name"].lower(): c for c in found["columns"]}
    mapping, missing = {}, []
    for src, dst in zip(columns, names):
        col = by_name.get(dst.lower())
        if col is None:
            missing.append(dst)
        else:
            mapping[src] = col
    if missing:
        raise LoadError("parse.columns_mismatch",
                        f"目标表 {found['name']} 缺少字段: {', '.join(missing)} "
                        f"(现有: {', '.join(c['name'] for c in found['columns'])})")

    actual = [mapping[c]["name"] for c in columns]
    types = [mapping[c]["data_type"] for c in columns]
    ph = "?" if target == "dameng" else "%s"
    q = lambda n: dd.quote(n, target)  # noqa: E731
    tbl = f"{q(found['schema'])}.{q(found['name'])}" if found.get("schema") and target != "mysql" else q(found["name"])
    insert = f"INSERT INTO {tbl} ({', '.join(q(c) for c in actual)}) VALUES"
    sql = f"{insert} ({', '.join([ph] * len(actual))})"

    opener = connectors.get(target).opener
    conn = opener(cfg, timeout_ms, writable=True)
    inserted = 0
    try:
        with conn.cursor() as cur:
            for start in range(0, len(rows), CHUNK):
                chunk = [[_coerce(v, types[i], target) for i, v in enumerate(r[:len(columns)])] for r in rows[start:start + CHUNK]]
                try:
                    if target == "postgresql":
                        from psycopg2.extras import execute_values
                        execute_values(cur, insert + " %s", chunk, page_size=CHUNK)
                    else:
                        cur.executemany(sql, chunk)
                except Exception as e:  # noqa: BLE001
                    msg = (str(e).strip().splitlines() or [type(e).__name__])[0][:300]
                    raise LoadError("parse.insert_failed", f"第 {start + 1} 行起写入失败: {msg}") from None
                inserted += len(chunk)
        conn.commit()
    except LoadError:
        conn.rollback()
        raise
    except Exception as e:  # noqa: BLE001
        conn.rollback()
        raise LoadError("parse.insert_failed", f"写入失败: {str(e)[:300]}") from None
    finally:
        conn.close()

    total = None
    try:
        ro = conns.connect(code, timeout_ms)
        with ro.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM {tbl}")
            total = int(cur.fetchone()[0])
        ro.close()
    except Exception:  # noqa: BLE001  回读失败不影响写入结果
        pass
    return {"inserted": inserted, "table": found["name"], "schema": found.get("schema"),
            "columns": actual, "total_rows": total, "sql": sql}
