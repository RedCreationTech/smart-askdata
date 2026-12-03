"""SQLite 单文件库连接器: 智治引擎 1-D2 "新增一种数据源不改动核心代码" 的实证靶子。

数据源配置里 database 就是文件绝对路径 (没有 host/port/user 概念)。连接一律用 URI mode=ro 打开,
这样既不会误建文件, 也不会给业务库留写入口; 元数据走 sqlite_master + PRAGMA table_info/foreign_key_list,
表注释恒为空 (SQLite 没有注释), 列画像与前五种库共用 base.profile_column。
"""
from __future__ import annotations

import os
import sqlite3
import urllib.request
from typing import Optional

from askdata.connectors.base import (ConnectorSpec, err as _err, infer_fks, make_sql_sampler,
                                     profile_column, PROFILE_ROWS)

SCHEMA = "main"


class _Cursor:
    """sqlite3 的 Cursor 没实现上下文管理器协议, 这里补齐成平台统一的 cursor() 用法。"""

    def __init__(self, cur):
        self._cur = cur

    def execute(self, sql: str, params=None):
        self._cur.execute(sql, params or ())

    def fetchall(self):
        return self._cur.fetchall()

    def fetchone(self):
        return self._cur.fetchone()

    def fetchmany(self, n: int):
        return self._cur.fetchmany(n)

    @property
    def description(self):
        return self._cur.description

    @property
    def rowcount(self):
        return self._cur.rowcount

    def close(self):
        self._cur.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False


class SqliteConn:
    def __init__(self, raw: sqlite3.Connection, path: str):
        self._raw, self.path = raw, path

    def cursor(self):
        return _Cursor(self._raw.cursor())

    def commit(self):
        pass                                  # mode=ro, 只留接口一致性

    def rollback(self):
        pass

    def close(self):
        self._raw.close()


def file_path(cfg: dict) -> str:
    path = (cfg.get("database") or "").strip()
    if not path:
        from askdata.compiler.execute import ExecutionError
        raise ExecutionError("datasource.invalid", "SQLite 数据源要把文件绝对路径填在“数据库/文件”一栏")
    return os.path.abspath(os.path.expanduser(path))


def open(cfg: dict, timeout_ms: int, writable: bool = False) -> SqliteConn:
    path = file_path(cfg)
    if not writable and not os.path.isfile(path):
        from askdata.compiler.execute import ExecutionError
        raise ExecutionError("datasource.file_missing", f"文件不存在: {path}")
    if writable:
        raw = sqlite3.connect(path, timeout=max(timeout_ms, 1) / 1000)
    else:
        raw = sqlite3.connect(f"file:{urllib.request.pathname2url(path)}?mode=ro",
                              uri=True, timeout=max(timeout_ms, 1) / 1000)
    return SqliteConn(raw, path)


def probe(conn, cfg: dict):
    with conn.cursor() as cur:
        cur.execute("SELECT sqlite_version()")
        version = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'")
        n = cur.fetchone()[0]
    return f"SQLite {version}", True, f"单文件库只读打开: {conn.path}; 共 {n} 张表/视图"


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def introspect(conn, cfg: dict, profile: bool = True) -> list[dict]:
    tables: dict[tuple, dict] = {}
    with conn.cursor() as cur:
        cur.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table','view')"
                    " AND name NOT LIKE 'sqlite_%' ORDER BY name")
        for name, otype in cur.fetchall():
            tb = {"schema": SCHEMA, "name": name, "type": "view" if otype == "view" else "table",
                  "comment": None, "row_estimate": None, "columns": []}
            tables[(SCHEMA, name)] = tb
            try:
                cur.execute(f"PRAGMA table_info({_quote(name)})")
                for cid, col, ctype, notnull, _dflt, pk in cur.fetchall():
                    tb["columns"].append({"name": col, "ordinal": cid + 1, "data_type": (ctype or "text").lower(),
                                          "nullable": not bool(notnull), "comment": None,
                                          "is_pk": bool(pk), "fk_ref": None})
                cur.execute(f"PRAGMA foreign_key_list({_quote(name)})")
                by_col = {c["name"]: c for c in tb["columns"]}
                for _id, _seq, tbl, fromc, toc, *_ in cur.fetchall():
                    c = by_col.get(fromc)
                    if c is not None and tbl and not c["fk_ref"]:
                        c["fk_ref"] = f"{SCHEMA}.{tbl}.{toc}"
                        c["fk_source"] = "declared"
                if tb["type"] == "table":
                    cur.execute(f"SELECT count(*) FROM {_quote(name)}")
                    tb["row_estimate"] = cur.fetchone()[0]
            except Exception as e:  # noqa: BLE001  单张表采集失败不影响整库扫描
                tb["profile_error"] = _err(e)

    # SQLite 没有表/列注释, 只有 main 一个 schema; 关系全靠命名推断, 与前四种 SQL 库同一套规则
    infer_fks(tables)
    if profile:
        with conn.cursor() as cur:
            for tb in tables.values():
                if tb["type"] != "table" or not tb["columns"]:
                    continue
                try:
                    cur.execute(f"SELECT * FROM {_quote(tb['name'])} LIMIT {PROFILE_ROWS}")
                    by_name = {c["name"]: c for c in tb["columns"]}
                    rows = cur.fetchall()
                    for i, n in enumerate(d[0] for d in cur.description):
                        if n in by_name:
                            by_name[n]["profile"] = profile_column([r[i] for r in rows])
                except Exception as e:  # noqa: BLE001
                    tb["profile_error"] = _err(e)

    out = []
    for tb in tables.values():
        for c in tb["columns"]:
            src = c.pop("fk_source", None)
            if src:
                c["profile"] = {**(c.get("profile") or {}), "fk_source": src}
        out.append(tb)
    return out


def sample(conn, cfg: dict, schema: Optional[str], table: str, limit: int) -> dict:
    return make_sql_sampler("sqlite", schema_prefix=False)(conn, cfg, schema, table, limit)


spec = ConnectorSpec(type="sqlite", label="SQLite 单文件库", default_port=0,
                     kind="sql", dialect="sqlite", queryable=False,   # 先接 指标1 三件事, 问数链路后续放开
                     opener=open, probe=probe, introspector=introspect, sampler=sample)
