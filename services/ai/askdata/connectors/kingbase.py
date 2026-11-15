"""金仓 KingbaseES 连接器: V8 默认兼容 PostgreSQL 网络协议, 连接复用 psycopg2。

-- 与 PostgreSQL 的实际差异 (已在 V8R3 实测) --
1. 无 pg_roles / pg_class 等 PG 系统目录 (系统视图为 sys_*), 连接探测与元数据采集改走
   sys_roles + information_schema;
2. 元数据 schema 名返回大写 (PUBLIC), 表/列名保留建表时大小写 (实例默认 case-insensitive);
3. statement_timeout / default_transaction_read_only 可用, 只读连接与 PG 一致。
"""
from __future__ import annotations

from askdata.connectors import postgresql as pg
from askdata.connectors.base import (ConnectorSpec, apply_fk_keys, infer_fks, json_value,
                                     make_sql_sampler, profile_column, PROFILE_ROWS)

SYS_SCHEMAS = "'information_schema','sys_catalog','sysaudit','sysmac','syslogical','sys'"

KES_TABLES = f"""
SELECT table_schema, table_name, CASE WHEN UPPER(table_type) = 'VIEW' THEN 'view' ELSE 'table' END, NULL, NULL
FROM information_schema.tables
WHERE LOWER(table_schema) NOT IN ({SYS_SCHEMAS}) AND table_schema NOT LIKE 'pg\\_%'
ORDER BY 1, 2"""

KES_COLUMNS = f"""
SELECT table_schema, table_name, column_name, ordinal_position,
       CASE WHEN LOWER(data_type) = 'character varying' AND character_maximum_length IS NOT NULL
                 THEN 'varchar(' || character_maximum_length || ')'
            WHEN LOWER(data_type) IN ('numeric','decimal') AND numeric_precision IS NOT NULL
                 THEN 'numeric(' || numeric_precision || ',' || COALESCE(numeric_scale, 0) || ')'
            ELSE LOWER(data_type) END,
       CASE WHEN is_nullable = 'YES' THEN 1 ELSE 0 END, NULL
FROM information_schema.columns
WHERE LOWER(table_schema) NOT IN ({SYS_SCHEMAS})
ORDER BY 1, 2, 4"""

KES_KEYS = f"""
SELECT 'p', tc.table_schema, tc.table_name, kcu.column_name, NULL, NULL, NULL
FROM information_schema.table_constraints tc
JOIN information_schema.key_column_usage kcu
  ON kcu.constraint_name = tc.constraint_name AND kcu.table_schema = tc.table_schema
WHERE tc.constraint_type = 'PRIMARY KEY' AND LOWER(tc.table_schema) NOT IN ({SYS_SCHEMAS})
UNION ALL
SELECT 'f', tc.table_schema, tc.table_name, kcu.column_name,
       ccu.table_schema, ccu.table_name, ccu.column_name
FROM information_schema.table_constraints tc
JOIN information_schema.key_column_usage kcu
  ON kcu.constraint_name = tc.constraint_name AND kcu.table_schema = tc.table_schema
JOIN information_schema.constraint_column_usage ccu
  ON ccu.constraint_name = tc.constraint_name AND ccu.table_schema = tc.table_schema
WHERE tc.constraint_type = 'FOREIGN KEY' AND LOWER(tc.table_schema) NOT IN ({SYS_SCHEMAS})"""


def probe(conn, cfg: dict):
    with conn.cursor() as cur:
        cur.execute("SHOW server_version")
        version = cur.fetchone()[0]
        superuser = False
        try:
            cur.execute("SELECT rolsuper FROM sys_roles WHERE rolname = current_user")
            superuser = bool((cur.fetchone() or [False])[0])
        except Exception:  # noqa: BLE001  个别版本列名不同, 退化为只看表权限
            conn.rollback()
        cur.execute("SELECT count(*) FROM information_schema.table_privileges WHERE grantee = current_user"
                    " AND privilege_type IN ('INSERT','UPDATE','DELETE','TRUNCATE')"
                    f" AND LOWER(table_schema) NOT IN ({SYS_SCHEMAS})")
        writes = cur.fetchone()[0]
        readonly = not superuser and not writes
        detail = "超级用户" if superuser else (f"对 {writes} 张表有写权限" if writes else "账号只有读权限")
    return version, readonly, detail


def introspect(conn, cfg: dict, profile: bool = True) -> list[dict]:
    tables: dict[tuple, dict] = {}
    with conn.cursor() as cur:
        cur.execute(KES_TABLES)
        for s, t, typ, comment, rows in cur.fetchall():
            tables[(s, t)] = {"schema": s, "name": t, "type": typ, "comment": comment,
                              "row_estimate": rows, "columns": []}
        cur.execute(KES_COLUMNS)
        for s, t, col, ordinal, typ, nullable, comment in cur.fetchall():
            if (s, t) in tables:
                tables[(s, t)]["columns"].append({"name": col, "ordinal": ordinal, "data_type": typ,
                                                  "nullable": bool(nullable), "comment": comment,
                                                  "is_pk": False, "fk_ref": None})
        cur.execute(KES_KEYS)
        apply_fk_keys(tables, cur.fetchall())
    infer_fks(tables)
    if profile:
        _profile_all(conn, tables)
    for tb in tables.values():
        for c in tb["columns"]:
            src = c.pop("fk_source", None)
            if src:
                c["profile"] = {**(c.get("profile") or {}), "fk_source": src}
    return list(tables.values())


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
            except Exception as e:  # noqa: BLE001
                tb["profile_error"] = (str(e).strip().splitlines() or [type(e).__name__])[0][:300]
                conn.rollback()
                continue
            for i, name in enumerate(names):
                col = by_col.get((s, t, name))
                if col is not None:
                    col["profile"] = profile_column([r[i] for r in rows])


spec = ConnectorSpec(type="kingbase", label="金仓 KingbaseES", default_port=54321,
                     # V8R3 已完成连接、元数据、预览、联邦和真实 DDL 验证；问数复用已验证的 PostgreSQL 方言守卫。
                     dialect="postgres", queryable=True,
                     opener=pg.open, probe=probe, introspector=introspect,
                     sampler=make_sql_sampler("postgres", schema_prefix=True))
