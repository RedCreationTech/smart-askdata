"""数据源 (05 §2.4, 06 §3.7): 连接配置解析、连通/只读测试、Schema 扫描、样例数据。

连接配置来源 (按优先级):
  1. 环境变量 ASKDATA_DATASOURCES (开发/测试覆盖, 含明文密码);
  2. 元数据库 askdata.datasource 记录: conn + secret_ciphertext (AES-256-GCM, 主密钥 ASKDATA_MASTER_KEY,
     附加数据 "datasource:<tenant_id>:<code>" 防止密文在记录间挪用)。Core 负责加密写入, 这里只解密读取。
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import threading
import time
from typing import Optional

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
from askdata import connectors                                    # noqa: E402
from askdata.connectors.base import (err as _err, infer_fks as _infer_fks,
                                    json_value as _json_value, profile_column as _profile)  # noqa: E402


def test_connection(conns, cfg: dict, timeout_ms: int = 10000) -> dict:
    """连通性 + 版本 + 只读验证, 具体探测由各连接器实现。"""
    t0 = time.monotonic()
    spec = connectors.get(cfg.get("type", "postgresql"))
    if spec is None or spec.opener is None:
        return {"ok": False, "latency_ms": 0, "error": f"不支持的数据源类型 {cfg.get('type')}"}
    try:
        conn = conns.open(cfg, timeout_ms)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "latency_ms": int((time.monotonic() - t0) * 1000), "error": _err(e)}
    try:
        latency = int((time.monotonic() - t0) * 1000)
        version, readonly, detail = spec.probe(conn, cfg)
        return {"ok": True, "latency_ms": latency, "version": str(version), "readonly": readonly,
                "readonly_detail": detail if readonly else detail + "; 系统仍以只读事务执行, 建议换成只读账号"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "latency_ms": int((time.monotonic() - t0) * 1000), "error": _err(e)}
    finally:
        conn.close()


# ============================================================================ Schema 扫描
def introspect(conns, code: str, dialect: Optional[str] = None, timeout_ms: int = 60000, profile: bool = True) -> dict:
    """元数据采集: 分发到数据源类型的连接器 (dialect 参数保留兼容, 实际由注册表决定)。"""
    cfg = conns.resolve(code)
    if cfg is None:
        from askdata.compiler.execute import ExecutionError
        raise ExecutionError("datasource.not_configured", f"数据源 {code} 未配置")
    spec = connectors.get(cfg.get("type", "postgresql"))
    if spec is None or spec.introspector is None:
        from askdata.compiler.execute import ExecutionError
        raise ExecutionError("datasource.unsupported", f"数据源类型 {cfg.get('type')} 不支持元数据采集")
    t0 = time.monotonic()
    conn = conns.connect(code, timeout_ms)
    try:
        tables = spec.introspector(conn, cfg, profile)
    finally:
        conn.close()
    return {"datasource": code, "dialect": spec.dialect or spec.type, "tables": tables,
            "duration_ms": int((time.monotonic() - t0) * 1000)}


# ============================================================================ 样例数据
def sample(conns, code: str, dialect: Optional[str] = None, schema: Optional[str] = None,
           table: str = "", limit: int = 20, timeout_ms: int = 15000,
           offset: int = 0, order_by: Optional[list[str]] = None) -> dict:
    """数据预览: SQL 类经 Guard 只读执行; 图类走 Cypher 采样。"""
    from askdata.compiler.execute import ExecutionError

    cfg = conns.resolve(code)
    if cfg is None:
        raise ExecutionError("datasource.not_configured", f"数据源 {code} 未配置")
    spec = connectors.get(cfg.get("type", "postgresql"))
    if spec is None or spec.sampler is None:
        raise ExecutionError("datasource.unsupported", f"数据源类型 {cfg.get('type')} 不支持数据预览")
    conn = conns.connect(code, timeout_ms)
    try:
        import inspect
        parameters = inspect.signature(spec.sampler).parameters
        supports_paging = ("offset" in parameters and "order_by" in parameters) or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values())
        if supports_paging:
            return spec.sampler(conn, cfg, schema, table, limit, offset=offset, order_by=order_by)
        if offset:
            raise ExecutionError("sample.pagination_unsupported", "该数据源适配器不支持分页")
        return {**spec.sampler(conn, cfg, schema, table, limit), "offset": 0, "limit": limit,
                "pageable": False, "has_more": False}
    finally:
        conn.close()


