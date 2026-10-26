"""达梦 (DM8) 连接器: 走 Oracle 风格数据字典 (ALL_TABLES/ALL_TAB_COLUMNS/ALL_CONSTRAINTS)。

驱动 dmPython 不在 PyPI, 需从达梦官网/安装目录获取后 pip install。缺驱动时连接测试会返回
明确的 driver.missing 错误, 不影响其他数据源。DM 支持 LIMIT 分页与双引号标识符, SQL 生成用 postgres 方言。
"""
from __future__ import annotations

from askdata.connectors.base import (ConnectorSpec, apply_fk_keys, infer_fks, make_sql_sampler,
                                     profile_column, PROFILE_ROWS)

OWNER = "SYS_CONTEXT('USERENV','CURRENT_SCHEMA')"

DM_TABLES = f"""
SELECT t.OWNER, t.TABLE_NAME, 'table', c.COMMENTS, NULL
FROM ALL_TABLES t LEFT JOIN ALL_TAB_COMMENTS c ON c.OWNER = t.OWNER AND c.TABLE_NAME = t.TABLE_NAME
WHERE t.OWNER = :owner
UNION ALL
SELECT v.OWNER, v.VIEW_NAME, 'view', c.COMMENTS, NULL
FROM ALL_VIEWS v LEFT JOIN ALL_TAB_COMMENTS c ON c.OWNER = v.OWNER AND c.TABLE_NAME = v.VIEW_NAME
WHERE v.OWNER = :owner
ORDER BY 1, 2"""

DM_COLUMNS = """
SELECT c.OWNER, c.TABLE_NAME, c.COLUMN_NAME, c.COLUMN_ID,
       c.DATA_TYPE || CASE WHEN c.DATA_TYPE IN ('VARCHAR','VARCHAR2','CHAR','NVARCHAR2') AND c.DATA_LENGTH > 0
                           THEN '(' || c.DATA_LENGTH || ')' ELSE '' END,
       CASE WHEN c.NULLABLE = 'Y' THEN 1 ELSE 0 END, m.COMMENTS
FROM ALL_TAB_COLUMNS c
LEFT JOIN ALL_COL_COMMENTS m ON m.OWNER = c.OWNER AND m.TABLE_NAME = c.TABLE_NAME AND m.COLUMN_NAME = c.COLUMN_NAME
WHERE c.OWNER = :owner
ORDER BY 1, 2, 4"""

DM_KEYS = """
SELECT 'p', cc.OWNER, cc.TABLE_NAME, cc.COLUMN_NAME, NULL, NULL, NULL
FROM ALL_CONSTRAINTS k JOIN ALL_CONS_COLUMNS cc ON cc.OWNER = k.OWNER AND cc.CONSTRAINT_NAME = k.CONSTRAINT_NAME
WHERE k.OWNER = :owner AND k.CONSTRAINT_TYPE = 'P'
UNION ALL
SELECT 'f', cc.OWNER, cc.TABLE_NAME, cc.COLUMN_NAME, rk.OWNER, rk.TABLE_NAME, rcc.COLUMN_NAME
FROM ALL_CONSTRAINTS k
JOIN ALL_CONS_COLUMNS cc ON cc.OWNER = k.OWNER AND cc.CONSTRAINT_NAME = k.CONSTRAINT_NAME
JOIN ALL_CONSTRAINTS rk ON rk.OWNER = k.R_OWNER AND rk.CONSTRAINT_NAME = k.R_CONSTRAINT_NAME
JOIN ALL_CONS_COLUMNS rcc ON rcc.OWNER = rk.OWNER AND rcc.CONSTRAINT_NAME = rk.CONSTRAINT_NAME AND rcc.POSITION = cc.POSITION
WHERE k.OWNER = :owner AND k.CONSTRAINT_TYPE = 'R'"""


def open(cfg: dict, timeout_ms: int):
    try:
        import dmPython
    except ImportError:
        from askdata.compiler.execute import ExecutionError
        raise ExecutionError("driver.missing",
                             "达梦驱动 dmPython 未安装: 请从达梦官网或安装目录获取后 pip install dmPython") from None
    conn = dmPython.connect(user=cfg.get("user"), password=cfg.get("password"),
                            server=cfg.get("host", "localhost"), port=int(cfg.get("port", 5236)),
                            connection_timeout=10)
    return conn


def _owner(cur) -> str:
    cur.execute(f"SELECT {OWNER} FROM DUAL")
    row = cur.fetchone()
    return (row[0] if row and row[0] else "SYSDBA")


def probe(conn, cfg: dict):
    with conn.cursor() as cur:
        version = None
        for sql in ("SELECT BANNER FROM V$VERSION", "SELECT VERSION() FROM DUAL"):
            try:
                cur.execute(sql)
                row = cur.fetchone()
                if row:
                    version = str(row[0])
                    break
            except Exception:  # noqa: BLE001
                continue
        try:
            cur.execute("SELECT 1 FROM DUAL")
            cur.fetchone()
        except Exception as e:  # noqa: BLE001
            raise e from None
    return version, False, "达梦账号权限未自动核验, 建议使用只读账号 (系统查询侧仍按只读约束执行)"


def introspect(conn, cfg: dict, profile: bool = True) -> list[dict]:
    tables: dict[tuple, dict] = {}
    with conn.cursor() as cur:
        owner = _owner(cur)
        cur.execute(DM_TABLES, {"owner": owner})
        for s, t, typ, comment, rows in cur.fetchall():
            tables[(s, t)] = {"schema": s, "name": t, "type": typ, "comment": comment or None,
                              "row_estimate": rows, "columns": []}
        cur.execute(DM_COLUMNS, {"owner": owner})
        for s, t, col, ordinal, typ, nullable, comment in cur.fetchall():
            if (s, t) in tables:
                tables[(s, t)]["columns"].append({"name": col, "ordinal": ordinal, "data_type": typ, "nullable": bool(nullable),
                                                  "comment": comment or None, "is_pk": False, "fk_ref": None})
        cur.execute(DM_KEYS, {"owner": owner})
        apply_fk_keys(tables, [(str(k), s, t, c, fs, ft, fc) for k, s, t, c, fs, ft, fc in cur.fetchall()])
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
                cur.execute(f'SELECT * FROM "{s}"."{t}" LIMIT {PROFILE_ROWS}')
                names = [d[0] for d in cur.description]
                rows = cur.fetchall()
            except Exception as e:  # noqa: BLE001
                tb["profile_error"] = (str(e).strip().splitlines() or [type(e).__name__])[0][:300]
                continue
            for i, name in enumerate(names):
                col = by_col.get((s, t, name))
                if col is not None:
                    col["profile"] = profile_column([r[i] for r in rows])


spec = ConnectorSpec(type="dameng", label="达梦 DM8", default_port=5236,
                     dialect="postgres", queryable=False,
                     opener=open, probe=probe, introspector=introspect,
                     sampler=make_sql_sampler("postgres", schema_prefix=True))
