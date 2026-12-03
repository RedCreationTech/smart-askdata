"""达梦 (DM8) 连接器: 走 Oracle 风格数据字典 (ALL_TABLES/ALL_TAB_COLUMNS/ALL_CONSTRAINTS)。

驱动: dmPython 不在 PyPI、也没有 macOS/ARM 发行包, 官方 JDBC 驱动在 Maven Central。因此连接与执行
交给 Core 进程的 JVM JDBC 驱动 (hongchuang.askdata.dm), 本连接器通过 askdata.connectors.jdbc_proxy
代理语句 —— 数据字典 SQL、列画像、方言判断、样例采样都仍在这里。DM 支持 LIMIT 分页与双引号标识符,
SQL 生成用 postgres 方言; 读语句已在真库上跑通, 因此 queryable=True, 达梦可以进自然语言问数链路。
"""
from __future__ import annotations

from askdata.connectors.base import (ConnectorSpec, apply_fk_keys, infer_fks, make_sql_sampler,
                                     profile_column, PROFILE_ROWS)

OWNER = "SYS_CONTEXT('USERENV','CURRENT_SCHEMA')"

DM_TABLES = f"""
SELECT t.OWNER, t.TABLE_NAME, 'table', c.COMMENTS, NULL
FROM ALL_TABLES t LEFT JOIN ALL_TAB_COMMENTS c ON c.OWNER = t.OWNER AND c.TABLE_NAME = t.TABLE_NAME
WHERE t.OWNER = :owner AND t.TABLE_NAME NOT LIKE '##%'
UNION ALL
SELECT v.OWNER, v.VIEW_NAME, 'view', c.COMMENTS, NULL
FROM ALL_VIEWS v LEFT JOIN ALL_TAB_COMMENTS c ON c.OWNER = v.OWNER AND c.TABLE_NAME = v.VIEW_NAME
WHERE v.OWNER = :owner AND v.VIEW_NAME NOT LIKE '##%'
ORDER BY 1, 2"""

DM_COLUMNS = """
SELECT c.OWNER, c.TABLE_NAME, c.COLUMN_NAME, c.COLUMN_ID,
       c.DATA_TYPE || CASE WHEN c.DATA_TYPE IN ('VARCHAR','VARCHAR2','CHAR','NVARCHAR2') AND c.DATA_LENGTH > 0
                           THEN '(' || c.DATA_LENGTH || ')'
                           WHEN c.DATA_TYPE IN ('DECIMAL','NUMERIC','NUMBER') AND c.DATA_PRECISION IS NOT NULL
                           THEN '(' || c.DATA_PRECISION || ',' || COALESCE(c.DATA_SCALE, 0) || ')'
                           ELSE '' END,
       CASE WHEN c.NULLABLE = 'Y' THEN 1 ELSE 0 END, m.COMMENTS
FROM ALL_TAB_COLUMNS c
LEFT JOIN ALL_COL_COMMENTS m ON m.OWNER = c.OWNER AND m.TABLE_NAME = c.TABLE_NAME AND m.COLUMN_NAME = c.COLUMN_NAME
WHERE c.OWNER = :owner
ORDER BY 1, 2, 4"""

# 主键列不能从 ALL_CONS_COLUMNS 取: 达梦对只有表级 SELECT 的只读账号把该视图过滤成 0 行
# (实测 COUNT(*)=0, 而同账号 ALL_CONSTRAINTS 有行、ALL_IND_COLUMNS 有行)。约束里的 INDEX_NAME
# 指向达梦自动建的主键索引 (形如 INDEX33555582), 用它与 ALL_IND_COLUMNS 关联即可拿到列。
DM_KEYS = """
SELECT 'p', k.OWNER, k.TABLE_NAME, ic.COLUMN_NAME, NULL, NULL, NULL
FROM ALL_CONSTRAINTS k
JOIN ALL_IND_COLUMNS ic ON ic.INDEX_OWNER = k.INDEX_OWNER AND ic.INDEX_NAME = k.INDEX_NAME
                       AND ic.TABLE_OWNER = k.OWNER AND ic.TABLE_NAME = k.TABLE_NAME
WHERE k.OWNER = :owner AND k.CONSTRAINT_TYPE = 'P' AND k.INDEX_NAME IS NOT NULL
UNION ALL
SELECT 'f', cc.OWNER, cc.TABLE_NAME, cc.COLUMN_NAME, rk.OWNER, rk.TABLE_NAME, rcc.COLUMN_NAME
FROM ALL_CONSTRAINTS k
JOIN ALL_CONS_COLUMNS cc ON cc.OWNER = k.OWNER AND cc.CONSTRAINT_NAME = k.CONSTRAINT_NAME
JOIN ALL_CONSTRAINTS rk ON rk.OWNER = k.R_OWNER AND rk.CONSTRAINT_NAME = k.R_CONSTRAINT_NAME
JOIN ALL_CONS_COLUMNS rcc ON rcc.OWNER = rk.OWNER AND rcc.CONSTRAINT_NAME = rk.CONSTRAINT_NAME AND rcc.POSITION = cc.POSITION
WHERE k.OWNER = :owner AND k.CONSTRAINT_TYPE = 'R'
"""

DM_FK_TABLES = """
SELECT DISTINCT k.OWNER, k.TABLE_NAME FROM ALL_CONSTRAINTS k
WHERE k.OWNER = :owner AND k.CONSTRAINT_TYPE = 'R'
"""


def open(cfg: dict, timeout_ms: int, writable: bool = False):
    """连接由 Core 进程的 JDBC 驱动承担 (见模块开头)。

    已保存的数据源只传编码, 口令由 Core 解密; 保存前的连接测试带 conn + password 走同一条通道。
    """
    from askdata.connectors.jdbc_proxy import ProxyConnection

    return ProxyConnection(cfg, timeout_ms, writable, target="dameng")


def _owner(cur) -> str:
    cur.execute(f"SELECT {OWNER} FROM DUAL")
    row = cur.fetchone()
    return (row[0] if row and row[0] else "SYSDBA")


def probe(conn, cfg: dict):
    risky: list[str] = []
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
        risky = _write_privileges(cur)
    return (version, not risky,
            "账号只有读权限" if not risky else "账号有 " + "/".join(risky) + " 权限")


WRITE_PRIVS = ("INSERT", "UPDATE", "DELETE", "TRUNCATE")


def _write_privileges(cur) -> list[str]:
    """达梦/Oracle 风格: 高权限角色 + 表级写权限 + 系统级 ANY TABLE 权限。"""
    risky: list[str] = []
    for sql, hits in (
        ("SELECT ROLE FROM SESSION_ROLES", ("DBA", "RESOURCE", "SYS_ADMIN", "SYSDBA")),
        ("SELECT DISTINCT PRIVILEGE FROM USER_TAB_PRIVS", WRITE_PRIVS),
        ("SELECT DISTINCT PRIVILEGE FROM USER_SYS_PRIVS", ("CREATE TABLE", "DROP ANY TABLE", "ALTER ANY TABLE")),
    ):
        try:
            cur.execute(sql)
            rows = [str(r[0]).upper() for r in cur.fetchall() if r[0]]
        except Exception:  # noqa: BLE001  老版本/受限账号可能没有这些视图, 视作未检出
            continue
        risky += [p for p in rows if p in hits or p.endswith("ANY TABLE")]
    return sorted(set(risky))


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
                tables[(s, t)]["columns"].append({"name": col, "ordinal": int(ordinal), "data_type": typ,
                                                  "nullable": bool(nullable), "comment": comment or None,
                                                  "is_pk": False, "fk_ref": None})
        cur.execute(DM_KEYS, {"owner": owner})
        apply_fk_keys(tables, [(str(k), s, t, c, fs, ft, fc) for k, s, t, c, fs, ft, fc in cur.fetchall()])
        cur.execute(DM_FK_TABLES, {"owner": owner})
        fk_tables = [(s, t) for s, t in cur.fetchall() if (s, t) in tables]
    for schema, table in fk_tables:
        keys = conn.foreign_keys(schema, table)
        if not keys:
            from askdata.compiler.execute import ExecutionError
            raise ExecutionError("dm.foreign_keys_incomplete", f"表 {schema}.{table} 存在外键但 JDBC 元数据不可见")
        apply_fk_keys(tables, keys)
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
                     dialect="postgres", queryable=True,
                     opener=open, probe=probe, introspector=introspect,
                     sampler=make_sql_sampler("postgres", schema_prefix=True))
