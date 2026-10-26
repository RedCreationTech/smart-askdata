"""PostgreSQL 连接器 (金仓复用其元数据查询, 见 kingbase.py)。"""
from __future__ import annotations

from typing import Optional

from askdata.connectors.base import (ConnectorSpec, apply_fk_keys, infer_fks, json_value,
                                     make_sql_sampler, profile_column, PROFILE_ROWS)

PG_TABLES = """
SELECT n.nspname, c.relname, CASE WHEN c.relkind IN ('v','m') THEN 'view' ELSE 'table' END,
       obj_description(c.oid, 'pg_class'), GREATEST(c.reltuples, 0)::bigint
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r','v','m','p') AND n.nspname NOT IN ('pg_catalog','information_schema')
  AND n.nspname NOT LIKE 'pg_toast%%' AND n.nspname NOT LIKE 'pg_temp%%'
ORDER BY 1, 2"""
PG_COLUMNS = """
SELECT n.nspname, c.relname, a.attname, a.attnum, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull,
       col_description(c.oid, a.attnum)
FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE a.attnum > 0 AND NOT a.attisdropped AND c.relkind IN ('r','v','m','p')
  AND n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%%'
ORDER BY 1, 2, 4"""
PG_KEYS = """
SELECT k.contype, n.nspname, c.relname, a.attname, fn.nspname, fc.relname, fa.attname
FROM pg_constraint k
JOIN pg_class c ON c.oid = k.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN LATERAL unnest(k.conkey) WITH ORDINALITY AS u(attnum, i) ON true
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = u.attnum
LEFT JOIN pg_class fc ON fc.oid = k.confrelid LEFT JOIN pg_namespace fn ON fn.oid = fc.relnamespace
LEFT JOIN pg_attribute fa ON fa.attrelid = fc.oid AND fa.attnum = k.confkey[u.i]
WHERE k.contype IN ('p','f') AND n.nspname NOT IN ('pg_catalog','information_schema')"""


def open(cfg: dict, timeout_ms: int, writable: bool = False):
    import psycopg2
    opts = f"-c statement_timeout={int(timeout_ms)}"
    if not writable:
        opts += " -c default_transaction_read_only=on"
    conn = psycopg2.connect(host=cfg.get("host", "localhost"), port=cfg.get("port", 5432), dbname=cfg["database"],
                            user=cfg.get("user"), password=cfg.get("password"),
                            options=opts, connect_timeout=10)
    if not writable:
        conn.set_session(readonly=True, autocommit=False)
    return conn


def _scalar(cur, sql: str):
    cur.execute(sql)
    row = cur.fetchone()
    return row[0] if row else None


def probe(conn, cfg: dict):
    with conn.cursor() as cur:
        version = _scalar(cur, "SHOW server_version")
        superuser = bool(_scalar(cur, "SELECT rolsuper FROM pg_roles WHERE rolname = current_user"))
        writes = _scalar(cur, "SELECT count(*) FROM information_schema.table_privileges WHERE grantee = current_user"
                              " AND privilege_type IN ('INSERT','UPDATE','DELETE','TRUNCATE')"
                              " AND table_schema NOT IN ('pg_catalog','information_schema')")
        readonly = not superuser and not writes
        detail = "账号只有读权限" if readonly else ("超级用户" if superuser else f"对 {writes} 张表有写权限")
    return version, readonly, detail


def introspect(conn, cfg: dict, profile: bool = True) -> list[dict]:
    from sqlglot import exp

    tables: dict[tuple, dict] = {}
    with conn.cursor() as cur:
        cur.execute(PG_TABLES)
        for s, t, typ, comment, rows in cur.fetchall():
            tables[(s, t)] = {"schema": s, "name": t, "type": typ, "comment": comment, "row_estimate": rows, "columns": []}
        cur.execute(PG_COLUMNS)
        for s, t, col, ordinal, typ, nullable, comment in cur.fetchall():
            if (s, t) in tables:
                tables[(s, t)]["columns"].append({"name": col, "ordinal": ordinal, "data_type": typ, "nullable": bool(nullable),
                                                  "comment": comment, "is_pk": False, "fk_ref": None})
        cur.execute(PG_KEYS)
        apply_fk_keys(tables, cur.fetchall())
    infer_fks(tables)
    if profile:
        _profile_all(conn, tables)
    return _finish(tables)


def _profile_all(conn, tables: dict) -> None:
    from sqlglot import exp

    by_col = {(t["schema"], t["name"], c["name"]): c for t in tables.values() for c in t["columns"]}
    with conn.cursor() as cur:
        for (s, t), tb in tables.items():
            tbl = exp.table_(t, db=s, quoted=True)
            sql = exp.select("*").from_(tbl).limit(PROFILE_ROWS).sql("postgres")
            try:
                cur.execute(sql)
                names = [d[0] for d in cur.description]
                rows = cur.fetchall()
            except Exception as e:  # noqa: BLE001  个别表读不了 (权限等) 不影响整体
                tb["profile_error"] = str(e).strip().splitlines()[0][:300] if str(e).strip() else type(e).__name__
                conn.rollback()          # 会话仍是只读 (set_session readonly)
                continue
            for i, name in enumerate(names):
                col = by_col.get((s, t, name))
                if col is not None:
                    col["profile"] = profile_column([r[i] for r in rows])


def _finish(tables: dict) -> list[dict]:
    out = []
    for tb in tables.values():
        for c in tb["columns"]:
            src = c.pop("fk_source", None)
            if src:
                c["profile"] = {**(c.get("profile") or {}), "fk_source": src}
        out.append(tb)
    return out


spec = ConnectorSpec(type="postgresql", label="PostgreSQL", default_port=5432,
                     dialect="postgres", queryable=True,
                     opener=open, probe=probe, introspector=introspect,
                     sampler=make_sql_sampler("postgres", schema_prefix=True))
