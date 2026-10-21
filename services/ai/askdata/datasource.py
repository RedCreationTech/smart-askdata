"""数据源 (05 §2.4, 06 §3.7): 连接配置解析、连通/只读测试、Schema 扫描、样例数据。

连接配置来源 (按优先级):
  1. 环境变量 ASKDATA_DATASOURCES (开发/测试覆盖, 含明文密码);
  2. 元数据库 askdata.datasource 记录: conn + secret_ciphertext (AES-256-GCM, 主密钥 ASKDATA_MASTER_KEY,
     附加数据 "datasource:<tenant_id>:<code>" 防止密文在记录间挪用)。Core 负责加密写入, 这里只解密读取。
"""
from __future__ import annotations

import base64
import datetime as dt
import decimal
import hashlib
import json
import logging
import os
import threading
import time
from typing import Any, Optional

log = logging.getLogger("askdata.datasource")

DEV_MASTER_PHRASE = "dev-askdata-master-key-change-me"
PROFILE_ROWS = 200


# ============================================================================ 密钥
def master_key() -> bytes:
    raw = os.environ.get("ASKDATA_MASTER_KEY", "").strip()
    if raw:
        key = base64.b64decode(raw)
        if len(key) != 32:
            raise ValueError("ASKDATA_MASTER_KEY 必须是 32 字节的 base64")
        return key
    return hashlib.sha256(DEV_MASTER_PHRASE.encode()).digest()


def _aad(tenant_id: int, code: str) -> bytes:
    return f"datasource:{tenant_id}:{code}".encode()


def encrypt_secret(plaintext: str, tenant_id: int, code: str, key: Optional[bytes] = None) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    return nonce + AESGCM(key or master_key()).encrypt(nonce, plaintext.encode(), _aad(tenant_id, code))


def decrypt_secret(blob: bytes, tenant_id: int, code: str, key: Optional[bytes] = None) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    blob = bytes(blob)
    return AESGCM(key or master_key()).decrypt(blob[:12], blob[12:], _aad(tenant_id, code)).decode()


# ============================================================================ 元数据库中的数据源
class MetaDatasources:
    """从元数据库读取数据源并解密密码; 结果缓存 ttl 秒, Core 修改数据源后调用 reload()。"""

    def __init__(self, dsn: str, ttl: float = 30.0):
        self.dsn, self.ttl = dsn, ttl
        self._cache: dict[str, dict] = {}
        self._at = 0.0
        self._lock = threading.Lock()

    def reload(self) -> dict[str, dict]:
        import psycopg2
        out = {}
        with psycopg2.connect(self.dsn) as conn, conn.cursor() as cur:
            cur.execute("SELECT tenant_id, code, type, conn, secret_ciphertext FROM askdata.datasource"
                        " WHERE status <> 'disabled'")
            for tenant_id, code, typ, c, secret in cur.fetchall():
                cfg = dict(c if isinstance(c, dict) else json.loads(c))
                cfg["type"] = typ
                if secret is not None:
                    try:
                        cfg["password"] = decrypt_secret(secret, tenant_id, code)
                    except Exception as e:  # noqa: BLE001  密钥不匹配等: 该数据源不可用, 不影响其他
                        log.warning("数据源 %s 密码解密失败: %s", code, e)
                        continue
                out[code] = cfg
        with self._lock:
            self._cache, self._at = out, time.monotonic()
        return out

    def get(self, code: str) -> Optional[dict]:
        with self._lock:
            fresh = time.monotonic() - self._at < self.ttl
            cfg = self._cache.get(code)
        if fresh and cfg is not None:
            return cfg
        return self.reload().get(code)

    def codes(self) -> list[str]:
        try:
            return sorted(self.reload())
        except Exception:  # noqa: BLE001
            return []


# ============================================================================ 连通 / 只读测试
def _scalar(cur, sql: str):
    cur.execute(sql)
    row = cur.fetchone()
    return row[0] if row else None


def test_connection(conns, cfg: dict, timeout_ms: int = 10000) -> dict:
    """连通性 + 版本 + 只读验证。系统总是以只读事务执行查询, 这里检查的是账号本身有没有写权限。"""
    t0 = time.monotonic()
    try:
        conn = conns.open(cfg, timeout_ms)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "latency_ms": int((time.monotonic() - t0) * 1000), "error": _err(e)}
    try:
        latency = int((time.monotonic() - t0) * 1000)
        with conn.cursor() as cur:
            if cfg.get("type", "postgresql") == "postgresql":
                version = _scalar(cur, "SHOW server_version")
                superuser = bool(_scalar(cur, "SELECT rolsuper FROM pg_roles WHERE rolname = current_user"))
                writes = _scalar(cur, "SELECT count(*) FROM information_schema.table_privileges WHERE grantee = current_user"
                                      " AND privilege_type IN ('INSERT','UPDATE','DELETE','TRUNCATE')"
                                      " AND table_schema NOT IN ('pg_catalog','information_schema')")
                readonly = not superuser and not writes
                detail = ("超级用户" if superuser else f"对 {writes} 张表有写权限" if writes else "账号只有读权限")
            else:
                version = _scalar(cur, "SELECT VERSION()")
                cur.execute("SHOW GRANTS")
                grants = " ".join(str(r[0]) for r in cur.fetchall()).upper()
                risky = [w for w in ("ALL PRIVILEGES", "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE") if w in grants]
                readonly = not risky
                detail = "账号只有读权限" if readonly else "账号有 " + "/".join(risky) + " 权限"
        return {"ok": True, "latency_ms": latency, "version": str(version), "readonly": readonly,
                "readonly_detail": detail if readonly else detail + "; 系统仍以只读事务执行, 建议换成只读账号"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "latency_ms": int((time.monotonic() - t0) * 1000), "error": _err(e)}
    finally:
        conn.close()


def _err(e: Exception) -> str:
    s = str(e).strip().splitlines()
    return s[0][:300] if s else type(e).__name__


# ============================================================================ Schema 扫描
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

MY_TABLES = """SELECT TABLE_SCHEMA, TABLE_NAME, CASE WHEN TABLE_TYPE = 'VIEW' THEN 'view' ELSE 'table' END,
       TABLE_COMMENT, TABLE_ROWS FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() ORDER BY 2"""
MY_COLUMNS = """SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, ORDINAL_POSITION, COLUMN_TYPE, IS_NULLABLE = 'YES',
       COLUMN_COMMENT, COLUMN_KEY = 'PRI' FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() ORDER BY 2, 4"""
MY_FKS = """SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, REFERENCED_TABLE_SCHEMA, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME
       FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA = DATABASE() AND REFERENCED_TABLE_NAME IS NOT NULL"""


def _json_value(v: Any) -> Any:
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray, memoryview)):
        return None
    return v


def _profile(values: list) -> dict:
    """基于前 PROFILE_ROWS 行的轻量画像: 空值率、样本内去重数、样例值、最小/最大值。"""
    n = len(values)
    non_null = [_json_value(v) for v in values if v is not None]
    distinct = list(dict.fromkeys(str(v) for v in non_null))
    out = {"sampled": n, "null_ratio": round(1 - len(non_null) / n, 3) if n else None,
           "distinct_in_sample": len(distinct), "samples": distinct[:5]}
    comparable = [v for v in non_null if isinstance(v, (int, float, str)) and not isinstance(v, bool)]
    if comparable and all(isinstance(v, (int, float)) for v in comparable):
        out["min"], out["max"] = min(comparable), max(comparable)
    elif comparable and all(isinstance(v, str) and len(v) >= 10 and v[4] == "-" for v in comparable):
        out["min"], out["max"] = min(comparable), max(comparable)
    return out


def introspect(conns, code: str, dialect: str, timeout_ms: int = 60000, profile: bool = True) -> dict:
    from sqlglot import exp

    t0 = time.monotonic()
    conn = conns.connect(code, timeout_ms)
    tables: dict[tuple, dict] = {}
    try:
        with conn.cursor() as cur:
            if dialect == "postgres":
                cur.execute(PG_TABLES)
                for s, t, typ, comment, rows in cur.fetchall():
                    tables[(s, t)] = {"schema": s, "name": t, "type": typ, "comment": comment, "row_estimate": rows, "columns": []}
                cur.execute(PG_COLUMNS)
                for s, t, col, ordinal, typ, nullable, comment in cur.fetchall():
                    if (s, t) in tables:
                        tables[(s, t)]["columns"].append({"name": col, "ordinal": ordinal, "data_type": typ, "nullable": bool(nullable),
                                                          "comment": comment, "is_pk": False, "fk_ref": None})
                cur.execute(PG_KEYS)
                keys = cur.fetchall()
            else:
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
                keys = [("f", s, t, c, fs, ft, fc) for s, t, c, fs, ft, fc in cur.fetchall()]
            by_col = {(t["schema"], t["name"], c["name"]): c for t in tables.values() for c in t["columns"]}
            for kind, s, t, c, fs, ft, fc in keys:
                col = by_col.get((s, t, c))
                if not col:
                    continue
                if kind == "p":
                    col["is_pk"] = True
                elif ft:
                    col["fk_ref"] = f"{fs}.{ft}.{fc}"
                    col["fk_source"] = "declared"
            _infer_fks(tables)
            if profile:
                for (s, t), tb in tables.items():
                    tbl = exp.table_(t, db=s if dialect == "postgres" else None, quoted=True)
                    sql = exp.select("*").from_(tbl).limit(PROFILE_ROWS).sql(dialect)
                    try:
                        cur.execute(sql)
                        names = [d[0] for d in cur.description]
                        rows = cur.fetchall()
                    except Exception as e:  # noqa: BLE001  个别表读不了 (权限等) 不影响整体
                        tb["profile_error"] = _err(e)
                        if dialect == "postgres":
                            conn.rollback()          # 会话仍是只读 (set_session readonly)
                        continue
                    for i, name in enumerate(names):
                        col = by_col.get((s, t, name))
                        if col is not None:
                            col["profile"] = _profile([r[i] for r in rows])
    finally:
        conn.close()
    for tb in tables.values():
        for c in tb["columns"]:
            src = c.pop("fk_source", None)
            if src:
                c["profile"] = {**(c.get("profile") or {}), "fk_source": src}
    return {"datasource": code, "dialect": dialect, "tables": list(tables.values()),
            "duration_ms": int((time.monotonic() - t0) * 1000)}


def _infer_fks(tables: dict) -> None:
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


# ============================================================================ 样例数据
def sample(conns, code: str, dialect: str, schema: str, table: str, limit: int = 20, timeout_ms: int = 15000) -> dict:
    """SELECT * ... LIMIT n, 同样经过 SQL Guard (单表白名单 + LIMIT 上限) 并以只读事务执行。"""
    from sqlglot import exp

    from askdata.compiler import guard

    limit = max(1, min(int(limit), 100))
    tbl = exp.table_(table, db=schema if dialect == "postgres" else None, quoted=True)
    sql = exp.select("*").from_(tbl).limit(limit).sql(dialect)
    guard.check(sql, dialect, guard.GuardContext(allowed_tables={table.lower()}, injected=[], max_limit=100))
    conn = conns.connect(code, timeout_ms)
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            names = [d[0] for d in cur.description]
            rows = [[_json_value(v) for v in r] for r in cur.fetchall()]
    finally:
        conn.close()
    return {"columns": names, "rows": rows, "sql": sql}
