"""数据库执行 (03 §7): 只读事务 + 超时 + 行数上限 + 结果规范化。"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import os
import time
from dataclasses import dataclass
from typing import Any, Optional

from askdata.compiler.compile import Compiled


class ExecutionError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Result:
    columns: list[dict]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    exec_ms: int
    warnings: list[str]

    def to_dict(self) -> dict:
        return {"columns": self.columns, "rows": self.rows, "row_count": self.row_count,
                "truncated": self.truncated, "exec_ms": self.exec_ms, "warnings": self.warnings}


class Connections:
    """数据源连接配置。

    解析顺序: 环境变量 ASKDATA_DATASOURCES (开发/测试覆盖, 含明文密码) → 元数据库 datasource 记录 (Core 加密写入,
    这里用 ASKDATA_MASTER_KEY 解密, 见 askdata/datasource.py)。
        ASKDATA_DATASOURCES='{"erp": {"type": "postgresql", "host": ..., "database": ..., "user": ..., "password": ...}, ...}'
    """

    def __init__(self, config: Optional[dict] = None, meta_dsn: Optional[str] = None):
        self.config = config if config is not None else json.loads(os.environ.get("ASKDATA_DATASOURCES", "{}"))
        self.meta = None
        if meta_dsn:
            from askdata.datasource import MetaDatasources
            self.meta = MetaDatasources(meta_dsn)

    def resolve(self, code: str) -> Optional[dict]:
        """按编码取连接配置, 并回填 code。

        回填的 code 供经 Core 代理的数据源使用 (达梦): Core 侧按编码解密口令, 明文口令不经过本进程。
        """
        cfg = self.config.get(code)
        inline = cfg is not None
        if cfg is None and self.meta is not None:
            try:
                cfg = self.meta.get(code)
            except Exception as e:  # noqa: BLE001
                raise ExecutionError("datasource.unavailable", f"读取数据源 {code} 配置失败: {e}") from None
        # Inline/environment connections already live in this process. Mark them so
        # the JVM-only connector can forward the supplied connection fields to Core.
        # Metadata-backed connections keep using only the code, so their decrypted
        # password never leaves Core.
        return {**cfg, "code": code, "_inline": inline} if cfg is not None else None

    def codes(self) -> list[str]:
        return sorted(set(self.config) | set(self.meta.codes() if self.meta else []))

    def connect(self, code: str, timeout_ms: int):
        c = self.resolve(code)
        if c is None:
            raise ExecutionError("datasource.not_configured", f"数据源 {code} 未配置")
        return self.open(c, timeout_ms)

    @staticmethod
    def open(c: dict, timeout_ms: int):
        """按配置打开连接, 分发到 askdata.connectors 注册表 (SQL 类均为只读连接)。"""
        from askdata import connectors

        t = c.get("type", "postgresql")
        spec = connectors.get(t)
        if spec is None or spec.opener is None:
            raise ExecutionError("datasource.unsupported", f"不支持的数据源类型 {t}")
        return spec.opener(c, timeout_ms)


def _norm(v: Any) -> Any:
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, dt.datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return v


def execute(compiled: Compiled, conns: Connections, timeout_ms: int = 30000) -> Result:
    t0 = time.monotonic()
    conn = conns.connect(compiled.datasource, timeout_ms)
    try:
        with conn.cursor() as cur:
            cur.execute(compiled.driver_sql, compiled.params)
            raw = cur.fetchmany(compiled.limit + 1)
        conn.rollback()
    except ExecutionError:
        raise
    except Exception as e:  # noqa: BLE001
        msg = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
        code = "datasource.timeout" if "timeout" in msg.lower() or "max_statement_time" in msg.lower() \
            or "canceling statement" in msg.lower() else "datasource.error"
        raise ExecutionError(code, msg) from None
    finally:
        conn.close()
    truncated = len(raw) > compiled.limit
    raw = raw[:compiled.limit]
    rows = []
    for r in raw:
        row = []
        for c, v in zip(compiled.columns, r):
            v = _norm(v)
            if c.value_labels and v is not None:
                key = str(v).lower() if isinstance(v, bool) else str(v)
                if key in ("0", "1") and "true" in c.value_labels:        # MySQL BOOLEAN = TINYINT
                    key = "true" if key == "1" else "false"
                v = c.value_labels.get(key, v)
            row.append(v)
        rows.append(row)
    warnings = _warnings(compiled, rows)
    return Result([c.to_dict() for c in compiled.columns], rows, len(rows), truncated,
                  int((time.monotonic() - t0) * 1000), warnings)


def _warnings(compiled: Compiled, rows: list[list[Any]]) -> list[str]:
    out = []
    if not rows:
        return ["empty"]
    for i, c in enumerate(compiled.columns):
        if c.kind not in ("metric", "compare"):
            continue
        vals = [r[i] for r in rows]
        nulls = sum(v is None for v in vals)
        if nulls * 2 > len(vals):
            out.append(f"null_ratio:{c.name}")
        if (c.format or {}).get("unit") == "%" and any(isinstance(v, (int, float)) and abs(v) > 10 for v in vals):
            out.append(f"outlier:{c.name}")
    return out
