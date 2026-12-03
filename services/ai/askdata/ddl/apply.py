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

    try:
        readback = verify(conns, code, spec, target)
    except Exception:
        # The commit succeeded. Preserve the receipt even if the second connection is unavailable.
        readback = {"ok": False, "reason": "catalog_unavailable"}
    return {**p, "dry_run": False, "executed": len(p["statements"]),
            "exec_ms": int((time.monotonic() - t0) * 1000), "readback": readback}


def verify(conns, code: str, spec: DdlSpec, target: str) -> dict:
    if target == "neo4j":
        return _verify_neo4j(conns, code, spec)
    tables = conns.connect(code, 30000)
    try:
        cfg = conns.resolve(code)
        introspected = connectors.get(target).introspector(tables, cfg, False)
        matches = [t for t in introspected if t["name"] == spec.table
                   and (not spec.schema or t["schema"] == spec.schema)]
        if len(matches) > 1 and not spec.schema and target in ("postgresql", "kingbase"):
            with tables.cursor() as cur:
                cur.execute("SELECT current_schema()")
                active_schema = cur.fetchone()[0]
            matches = [t for t in matches if t["schema"] == active_schema]
    finally:
        tables.close()
    if len(matches) != 1:
        return {"ok": False, "reason": "ambiguous_table" if matches else "table_not_found"}
    found = matches[0]
    expect = {k.lower(): v for k, v in dd.expected_columns(spec, target).items()}
    actual = {c["name"].lower(): c for c in found["columns"]}
    logical = {c.name.lower(): c for c in spec.columns}
    cols = []
    for name, exp in expect.items():
        actual_col = actual.get(name) or {}
        act = actual_col.get("data_type")
        exp_args = re.search(r"\(([^)]+)\)", exp)
        act_args = re.search(r"\(([^)]+)\)", act or "")
        args_ok = not exp_args or bool(act_args and re.sub(r"\s+", "", exp_args.group(1)) ==
                                      re.sub(r"\s+", "", act_args.group(1)))
        type_ok = act is not None and norm_type(exp) == norm_type(act) and args_ok
        nullable_ok = actual_col.get("nullable") is not None and actual_col["nullable"] == logical[name].nullable
        pk_ok = actual_col.get("is_pk") is not None and actual_col["is_pk"] == logical[name].pk
        cols.append({"name": name, "expected": exp, "actual": act, "type_ok": type_ok,
                     "expected_nullable": logical[name].nullable, "actual_nullable": actual_col.get("nullable"),
                     "nullable_ok": nullable_ok, "expected_pk": logical[name].pk,
                     "actual_pk": actual_col.get("is_pk"), "pk_ok": pk_ok,
                     "ok": type_ok and nullable_ok and pk_ok})
    extra = sorted(set(actual) - set(expect))
    ok = all(c["ok"] for c in cols) and not extra
    return {"ok": ok, "table": found["name"], "schema": found["schema"], "columns": cols, "extra_columns": extra}


def _verify_neo4j(conns, code: str, spec: DdlSpec) -> dict:
    expected = dd.neo4j_schema(spec)
    actual = set()
    wanted = {obj[0] for obj in expected}
    details = []
    conn = conns.connect(code, 30000)
    try:
        with conn.cursor() as cur:
            for catalog in ("CONSTRAINTS", "INDEXES"):
                cur.execute(f"SHOW {catalog} YIELD name, type, entityType, labelsOrTypes, properties "
                            "RETURN name, type, entityType, labelsOrTypes, properties")
                for name, kind, entity, labels, props in cur.fetchall():
                    if name in wanted:
                        actual.add((name, kind, entity, tuple(labels or ()), tuple(props or ())))
                        details.append({"name": name, "kind": kind, "entity": entity,
                                        "labels": labels, "properties": props})
    finally:
        conn.close()
    names = [obj[0] for obj in expected]
    found = [name for name, kind, entity, label, props in expected
             if (name, kind, entity, (label,), tuple(props)) in actual]
    return {"ok": len(found) == len(expected), "constraints": names, "found": found, "objects": details,
            "missing": [n for n in names if n not in found]}
