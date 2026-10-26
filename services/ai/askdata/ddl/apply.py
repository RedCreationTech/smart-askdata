"""建表执行 + 回读验证。

流程: IR → 方言 DDL → guard 静态审查 → (确认后) 可写连接执行 → 元数据回读比对。
执行默认只做 dry-run, 必须显式 confirm=true 才落库。
"""
from __future__ import annotations

import re
import time

from askdata import connectors
from askdata.ddl import compile as dd
from askdata.ddl import guard
from askdata.ddl.ir import DdlError, DdlSpec

TYPE_ALIAS = {
    "int": "integer", "integer": "integer", "int4": "integer", "serial": "integer",
    "bigint": "bigint", "int8": "bigint", "bigserial": "bigint",
    "smallint": "smallint", "int2": "smallint",
    "numeric": "decimal", "decimal": "decimal", "number": "decimal",
    "character": "varchar", "varchar": "varchar", "varchar2": "varchar", "nvarchar": "varchar", "nvarchar2": "varchar",
    "char": "char", "bpchar": "char", "nchar": "char",
    "text": "text", "clob": "text", "longtext": "text", "mediumtext": "text", "tinytext": "text",
    "boolean": "boolean", "bool": "boolean", "bit": "bit", "tinyint": "tinyint",
    "date": "date", "datetime": "datetime", "timestamp": "timestamp", "time": "time",
    "json": "json", "jsonb": "json",
    "bytea": "blob", "blob": "blob", "longblob": "blob", "mediumblob": "blob", "tinyblob": "blob", "binary": "blob",
    "uuid": "uuid",
}


def norm_type(t: str) -> str:
    base = re.split(r"[ (\[\]]", (t or "").strip().lower(), maxsplit=1)[0]
    return TYPE_ALIAS.get(base, base)


def plan(spec: DdlSpec, target: str) -> dict:
    try:
        stmts = guard.check_all(dd.compile_ddl(spec, target))
    except guard.DdlViolation as e:
        raise DdlError("ddl.guard_violation", e.message) from None
    return {"target": target, "statements": stmts,
            "constraint_names": dd._neo4j_constraint_names(spec) if target == "neo4j" else []}


def run(conns, code: str, spec: DdlSpec, confirm: bool = False, dry_run: bool = True) -> dict:
    from askdata.compiler.execute import ExecutionError

    cfg = conns.resolve(code)
    if cfg is None:
        raise ExecutionError("datasource.not_configured", f"数据源 {code} 未配置")
    target = cfg.get("type", "postgresql")
    p = plan(spec, target)
    if dry_run:
        return {**p, "dry_run": True, "executed": 0}
    if not confirm:
        raise DdlError("ddl.confirm_required", "建表会真实修改目标库, 需显式确认 (confirm=true) 后执行")

    spec_conn = connectors.get(target)
    if spec_conn is None:
        raise DdlError("ddl.unsupported_target", f"目标库 {target} 不支持建表")
    t0 = time.monotonic()
    conn = spec_conn.opener(cfg, 30000, writable=True)
    try:
        with conn.cursor() as cur:
            for s in p["statements"]:
                cur.execute(s)
        conn.commit()
    except Exception as e:  # noqa: BLE001
        conn.rollback()
        msg = (str(e).strip().splitlines() or [type(e).__name__])[0][:300]
        raise DdlError("ddl.execution_failed", f"目标库执行失败: {msg}") from None
    finally:
        conn.close()

    readback = verify(conns, code, spec, target)
    return {**p, "dry_run": False, "executed": len(p["statements"]),
            "exec_ms": int((time.monotonic() - t0) * 1000), "readback": readback}


def verify(conns, code: str, spec: DdlSpec, target: str) -> dict:
    if target == "neo4j":
        return _verify_neo4j(conns, code, spec)
    tables = conns.connect(code, 30000)
    try:
        cfg = conns.resolve(code)
        introspected = connectors.get(target).introspector(tables, cfg, False)
    finally:
        tables.close()
    found = None
    for t in introspected:
        if t["name"].lower() == spec.table.lower() and (not spec.schema or str(t["schema"]).lower() == spec.schema.lower()):
            found = t
            break
    if found is None:
        return {"ok": False, "reason": "table_not_found"}
    expect = {k.lower(): v for k, v in dd.expected_columns(spec, target).items()}
    actual = {c["name"].lower(): c["data_type"] for c in found["columns"]}
    cols = []
    for name, exp in expect.items():
        act = actual.get(name)
        cols.append({"name": name, "expected": exp, "actual": act,
                     "ok": act is not None and norm_type(exp) == norm_type(act)})
    extra = sorted(set(actual) - set(expect))
    ok = all(c["ok"] for c in cols) and not extra
    return {"ok": ok, "table": found["name"], "schema": found["schema"], "columns": cols, "extra_columns": extra}


def _verify_neo4j(conns, code: str, spec: DdlSpec) -> dict:
    names = dd._neo4j_constraint_names(spec)
    conn = conns.connect(code, 30000)
    existing = set()
    with conn.cursor() as cur:
        for sql in ("SHOW CONSTRAINTS YIELD name RETURN name", "SHOW INDEXES YIELD name RETURN name"):
            try:
                cur.execute(sql)
                existing |= {r[0] for r in cur.fetchall()}
            except Exception:  # noqa: BLE001
                continue
    conn.close()
    found = [n for n in names if n in existing]
    return {"ok": len(found) == len(names), "constraints": names, "found": found,
            "missing": [n for n in names if n not in existing]}
