"""Core JDBC 代理: 没有 Python 驱动的数据源 (达梦) 借用 Core 进程里的 JVM JDBC 驱动执行语句。

AI Plane 侧拿到的仍是 DB-API 风格的连接对象 (cursor / execute / fetchall / description / commit /
rollback / close), 元数据组装、方言判断、只读检查都留在各连接器里, 跨进程的只有 “驱动 + 执行” 这一层。

对端是 Core 的 /api/internal/v1/dm/*:
  * 共享服务令牌 AI_PLANE_TOKEN, 且只接受本机或 ASKDATA_INTERNAL_PEERS 显式放行的来源地址;
  * 语句白名单 (读: SELECT / WITH; 写: CREATE TABLE / CREATE INDEX / COMMENT ON)、单语句约束与审计都在 Core 侧;
  * 已保存的数据源只传编码, 口令由 Core 用主密钥就地解密, 不经过本进程; 保存前的连接测试才带明文口令。

环境变量: ASKDATA_CORE_URL (默认 http://127.0.0.1:3000)、AI_PLANE_TOKEN。
"""
from __future__ import annotations

import datetime
import decimal
import os
import re
from typing import Any, Optional

import httpx

from askdata.connectors.base import err as _err

PREFIX = "/api/internal/v1/dm"
_READ_RE = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)
_CONN_KEYS = ("type", "host", "port", "database", "user", "uri")
_PYFORMAT_RE = re.compile(r"%\(([A-Za-z_][A-Za-z0-9_]*)\)s")


def _to_driver_params(sql: str, params: Optional[dict]):
    """问数编译器按 pyformat (%(p1)s) 出参数; JDBC 通道用 :name, 这里做一次风格转换。

    只在确实带参数时替换 %% (与 psycopg2/pymysql 一致: 无参数时不解释百分号), 避免把
    LIKE '50%%' 之外的普通百分号 (如 '完成率 50%') 误吃掉一个。
    """
    if not params:
        return sql, params
    out = _PYFORMAT_RE.sub(lambda m: ":" + m.group(1), sql)
    if out != sql:
        out = out.replace("%%", "%")
    return out, params


def _jsonable(v):
    """参数要经 HTTP/JSON 送到 Core 再绑进 JDBC, 驱动原生类型先转成可序列化形式。

    日期/时间用 ISO 串、金额用十进制串 (达梦按目标列类型隐式转换, 转 float 会丢精度), 二进制不支持。
    """
    if v is None or isinstance(v, (str, bool, int, float)):
        return v
    if isinstance(v, decimal.Decimal):
        return str(v)
    if isinstance(v, datetime.datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, (datetime.date, datetime.time)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray)):
        raise ProxyError("dm.param_unsupported", "达梦通道暂不支持二进制参数")
    return str(v)


class ProxyError(RuntimeError):
    """内部通道错误: 带 code, 便于上层按 datasource.unavailable / dm.* 归类。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def core_url() -> str:
    return (os.environ.get("ASKDATA_CORE_URL") or "http://127.0.0.1:3000").rstrip("/")


def _token() -> str:
    return os.environ.get("AI_PLANE_TOKEN") or "dev-ai-plane-token"


def _call(path: str, payload: dict, timeout_s: float) -> dict:
    url = core_url() + PREFIX + path
    try:
        resp = httpx.post(url, json=payload, timeout=timeout_s,
                          headers={"Authorization": f"Bearer {_token()}"})
    except httpx.HTTPError as e:
        raise ProxyError("internal.unreachable", f"Core 内部通道不可达 ({url}): {_err(e)}") from None
    if resp.status_code >= 400:
        code, message = "internal.error", f"Core 内部通道返回 HTTP {resp.status_code}"
        try:
            e = ((resp.json() or {}).get("error") or {})
            code = e.get("code") or code
            message = e.get("message") or message
        except Exception:  # noqa: BLE001  错误体不是 JSON 时保留状态码信息
            pass
        raise ProxyError(code, message)
    return resp.json() or {}


class ProxyCursor:
    """一次一条语句的游标: 结果整页取回后缓存在本地, 供 fetchone / fetchall 读取。"""

    arraysize = 1

    def __init__(self, conn: "ProxyConnection"):
        self._conn = conn
        self._columns: list[str] = []
        self._rows: list[tuple] = []
        self._pos = 0
        self.rowcount = -1
        self.closed = False

    # ---- 执行 -------------------------------------------------------------
    def execute(self, operation: str, params: Optional[dict] = None) -> int:
        self._check_open()
        sql = (operation or "").strip()
        if _READ_RE.match(sql):
            out = self._conn._post("/query", self._payload(sql, params))
            self._columns = list(out.get("columns") or [])
            self._rows = [tuple(r) for r in (out.get("rows") or [])]
            self._pos = 0
            self.rowcount = len(self._rows)
            if out.get("truncated"):
                raise ProxyError("dm.result_truncated",
                                 f"达梦通道单次返回已达上限, 请改小扫描范围 (当前 {self.rowcount} 行)")
            return self.rowcount
        out = self._conn._post("/execute", self._payload(sql, params))
        self._columns, self._rows, self._pos = [], [], 0
        self.rowcount = int(out.get("update_count") or 0)
        return self.rowcount

    def executemany(self, operation: str, seq_of_parameters: list) -> int:
        raise ProxyError("dm.write_not_supported",
                         "达梦经 Core 的 JDBC 通道只用于查询与建库建表, 批量写入请改用可直连的数据源")

    # ---- 取结果 -----------------------------------------------------------
    def fetchone(self):
        self._check_open()
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchall(self) -> list[tuple]:
        self._check_open()
        rows = self._rows[self._pos:]
        self._pos = len(self._rows)
        return rows

    def fetchmany(self, size: int = arraysize) -> list[tuple]:
        self._check_open()
        rows = self._rows[self._pos:self._pos + size]
        self._pos += len(rows)
        return rows

    @property
    def description(self):
        return [(c, None, None, None, None, None, None) for c in self._columns] if self._columns else None

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def _payload(self, sql: str, params: Optional[dict]) -> dict:
        sql, params = _to_driver_params(sql, params)
        p: dict[str, Any] = {"handle": self._conn.handle, "sql": sql}
        if params:
            p["params"] = {k: _jsonable(v) for k, v in params.items()} if isinstance(params, dict) \
                else [_jsonable(v) for v in params]
        return p

    def _check_open(self):
        if self.closed:
            raise ProxyError("dm.cursor_closed", "游标已关闭")
        if self._conn.closed:
            raise ProxyError("dm.session_closed", "达梦会话已关闭")


class ProxyConnection:
    """一次 Core 侧 JDBC 会话的代理 (handle 由 /open 返回, 空闲超时后服务端回收)。"""

    def __init__(self, cfg: dict, timeout_ms: int = 10000, writable: bool = False, target: str = "dameng"):
        self.writable = bool(writable)
        self.closed = False
        self.target = target
        self._timeout_s = max(15.0, (timeout_ms or 10000) / 1000.0 + 20.0)
        payload: dict[str, Any] = {"target": target, "writable": self.writable,
                                   "timeout_ms": timeout_ms}
        if cfg.get("code") and not cfg.get("_inline"):
            payload["code"] = cfg["code"]
        else:
            payload["conn"] = {k: cfg[k] for k in _CONN_KEYS if cfg.get(k) is not None}
            payload["password"] = cfg.get("password")
        out = self._post("/open", payload)
        self.handle = out["handle"]
        self.writable = bool(out.get("writable", self.writable))

    # ---- 会话操作 ---------------------------------------------------------
    def cursor(self) -> ProxyCursor:
        if self.closed:
            raise ProxyError("dm.session_closed", "达梦会话已关闭")
        return ProxyCursor(self)

    def foreign_keys(self, schema: str, table: str) -> list[tuple]:
        """通过同一只读 JDBC 会话读取声明外键。"""
        if self.closed:
            raise ProxyError("dm.session_closed", "达梦会话已关闭")
        out = self._post("/foreign-keys", {"handle": self.handle, "schema": schema, "table": table})
        return [tuple(row) for row in out.get("rows", [])]

    def commit(self):
        if not self.closed and self.writable:
            self._post("/commit", {"handle": self.handle})

    def rollback(self):
        if not self.closed and self.writable:
            self._post("/rollback", {"handle": self.handle})

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self._post("/close", {"handle": self.handle})
            except ProxyError:
                pass  # 会话可能已被服务端回收, 关闭是尽力而为

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def _post(self, path: str, payload: dict) -> dict:
        return _call(path, payload, self._timeout_s)
