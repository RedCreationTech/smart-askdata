"""MySQL / MariaDB 连接器。"""
from __future__ import annotations

from askdata.connectors.base import (ConnectorSpec, apply_fk_keys, infer_fks, make_sql_sampler,
                                     profile_column, PROFILE_ROWS)

MY_TABLES = """SELECT TABLE_SCHEMA, TABLE_NAME, CASE WHEN TABLE_TYPE = 'VIEW' THEN 'view' ELSE 'table' END,
       TABLE_COMMENT, TABLE_ROWS FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() ORDER BY 2"""
MY_COLUMNS = """SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, ORDINAL_POSITION, COLUMN_TYPE, IS_NULLABLE = 'YES',
       COLUMN_COMMENT, COLUMN_KEY = 'PRI' FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() ORDER BY 2, 4"""
MY_FKS = """SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, REFERENCED_TABLE_SCHEMA, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME
       FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA = DATABASE() AND REFERENCED_TABLE_NAME IS NOT NULL"""


def open(cfg: dict, timeout_ms: int, writable: bool = False):
    import pymysql
    conn = pymysql.connect(host=cfg.get("host", "localhost"), port=int(cfg.get("port", 3306)), database=cfg["database"],
                           user=cfg.get("user"), password=cfg.get("password", ""), charset="utf8mb4",
                           connect_timeout=10, read_timeout=max(1, timeout_ms // 1000 + 5))
    with conn.cursor() as cur:
        try:
            cur.execute(f"SET SESSION MAX_EXECUTION_TIME={int(timeout_ms)}")        # MySQL
        except Exception:  # noqa: BLE001
            cur.execute(f"SET SESSION max_statement_time={timeout_ms / 1000:.3f}")  # MariaDB
        if not writable:
            cur.execute("START TRANSACTION READ ONLY")
    return conn


def probe(conn, cfg: dict):
    with conn.cursor() as cur:
        cur.execute("SELECT VERSION()")
        version = cur.fetchone()[0]
        cur.execute("SHOW GRANTS")
        grants = " ".join(str(r[0]) for r in cur.fetchall()).upper()
        risky = [w for w in ("ALL PRIVILEGES", "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE") if w in grants]
        readonly = not risky
        detail = "账号只有读权限" if readonly else "账号有 " + "/".join(risky) + " 权限"
    return version, readonly, detail


def introspect(conn, cfg: dict, profile: bool = True) -> list[dict]:
    tables: dict[tuple, dict] = {}
    with conn.cursor() as cur:
        cur.execute(MY_TABLES)
        for s, t, typ, comment, rows in cur.fetchall():
            tables[(s, t)] = {"schema": s, "name": t, "type": typ, "comment": comment or None,
                              "row_estimate": rows, "columns": []}
        cur.execute(MY_COLUMNS)
        for s, t, col, ordinal, typ, nullable, comment, pk in cur.fetchall():
            if (s, t) in tables:
                tables[(s, t)]["columns"].append({"name": col, "ordinal": ordinal, "data_type": typ, "nullable": bool(nullable),
                                                  "comment": comment or None, "is_pk": bool(pk), "fk_ref": None})
        cur.execute(MY_FKS)
        apply_fk_keys(tables, [("f", s, t, c, fs, ft, fc) for s, t, c, fs, ft, fc in cur.fetchall()])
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
    by_col = {(t["schema"], t["name"], c["name"]): c for t in tables.values() for c in t["columns"]}
    with conn.cursor() as cur:
        for (s, t), tb in tables.items():
            try:
                cur.execute(f"SELECT * FROM `{t}` LIMIT {PROFILE_ROWS}")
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


spec = ConnectorSpec(type="mysql", label="MySQL", default_port=3306,
                     dialect="mysql", queryable=True,
                     opener=open, probe=probe, introspector=introspect,
                     sampler=make_sql_sampler("mysql", schema_prefix=False))
