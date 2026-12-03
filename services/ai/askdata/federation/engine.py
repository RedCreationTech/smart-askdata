"""跨源逻辑视图执行引擎 (指标 4)。

在进程内 DuckDB 上执行用户 SQL:
  * PostgreSQL / MySQL / 金仓: 优先 ATTACH 直连 (READ_ONLY), 谓词/聚合尽量下推;
  * 达梦及直连失败的数据源: 按引用表抽取到 DuckDB 内存表后参与计算 (行数有上限, 会给出告警);
  * Neo4j: 节点标签与关系类型各投影成一张表 (node_id / rel_id + 起止 elementId + 属性),
    同样抽取进内存库, 因此图谱数据可以和关系表在同一个视图 SQL 里 join (4-B2)。

无论哪种方式, 用户 SQL 里的 `erp.public.sales_order` 都会重写为内存库里的本地视图/表,
避免依赖 DuckDB 的 catalog 解析, 也让错误信息只暴露用户自己写的名字。
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import os
import threading
import time
from typing import Any, Optional, Sequence

import duckdb
from sqlglot import exp

from askdata import connectors
from askdata.compiler.execute import ExecutionError
from askdata.federation import sql as fsql
from askdata.federation.sql import FederationError

ROW_CAP = max(1000, int(os.environ.get("ASKDATA_FEDERATION_ROW_CAP", "200000")))
ATTACH_TYPES = {"postgresql", "mysql", "kingbase"}
SYSTEM_SCHEMAS = {"information_schema", "pg_catalog", "sys_catalog", "sysaudit", "sysmac", "syslogical", "sys"}


def _bad(code: str, message: str):
    raise FederationError(code, message)


def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _source_codes(conns, parsed: fsql.Parsed, sources: Optional[list[str]]) -> dict[str, dict]:
    declared = {str(c).strip().lower() for c in (sources or []) if str(c).strip()}
    if not declared:
        _bad("federation.sources_required", "请选择视图涉及的数据源")
    extra = parsed.sources - declared
    if extra:
        _bad("federation.source_not_declared",
             "SQL 引用了未选择的数据源: " + ", ".join(sorted(extra)))
    out = {}
    for code in sorted(parsed.sources):
        cfg = conns.resolve(code)
        if cfg is None:
            _bad("federation.source_missing", f"数据源 {code} 未配置或已停用")
        spec = connectors.get(cfg.get("type"))
        if spec is None or spec.kind not in ("sql", "graph"):
            _bad("federation.source_unsupported",
                 f"数据源 {code} ({cfg.get('type')}) 不支持跨源联邦查询")
        out[code] = {"cfg": cfg, "spec": spec}
    return out


def _type_info(cfg: dict) -> str:
    return cfg.get("type", "postgresql")


# ---------------------------------------------------------------- 直连
def _load_ext(con, ext: str):
    bundled = os.environ.get("ASKDATA_DUCKDB_EXTENSION_DIR", "").strip()
    offline = os.environ.get("ASKDATA_OFFLINE", "").lower() in ("1", "true", "yes")
    if bundled:
        path = os.path.join(bundled, f"{ext}.duckdb_extension")
        if os.path.isfile(path):
            escaped = path.replace("'", "''")
            con.execute(f"LOAD '{escaped}'")
            return
    try:
        con.execute(f"LOAD {ext}")
    except Exception as e:  # noqa: BLE001
        if offline:
            _bad("federation.offline_extension_missing",
                 f"离线模式缺少 DuckDB 扩展 {ext}; 请把 {ext}.duckdb_extension 放入 "
                 "ASKDATA_DUCKDB_EXTENSION_DIR 后重启")
        con.execute(f"INSTALL {ext}")
        con.execute(f"LOAD {ext}")


def _attach(con, alias: str, cfg: dict):
    typ = _type_info(cfg)
    if typ in ("postgresql", "kingbase"):
        _load_ext(con, "postgres_scanner")
        parts = {
            "host": cfg.get("host", "localhost"),
            "port": cfg.get("port", 5432),
            "dbname": cfg.get("database"),
            "user": cfg.get("user"),
            "password": cfg.get("password", ""),
            "connect_timeout": 10,
        }
        opts = " ".join(f"{k}='{str(v).replace(chr(39), chr(39) * 2)}'" for k, v in parts.items())
        con.execute(f"ATTACH '{opts.replace(chr(39), chr(39) * 2)}' AS {_q(alias)} (TYPE POSTGRES, READ_ONLY)")
    elif typ == "mysql":
        _load_ext(con, "mysql_scanner")
        parts = {
            "host": cfg.get("host", "localhost"),
            "port": cfg.get("port", 3306),
            "user": cfg.get("user"),
            "password": cfg.get("password", ""),
            "database": cfg.get("database"),
        }
        # mysql_scanner 的 conninfo 不接受引号包裹的值; 含空格等特殊字符时直连会失败, 由 auto 模式回退到抽取
        opts = " ".join(f"{k}={v}" for k, v in parts.items() if v is not None)
        con.execute(f"ATTACH '{opts.replace(chr(39), chr(39) * 2)}' AS {_q(alias)} (TYPE MYSQL, READ_ONLY)")
    else:
        _bad("federation.attach_unsupported", f"{typ} 不支持直连联邦")


def _pick(rows: list[tuple], preferred: Optional[str], source: str, table: str, schema: Optional[str]):
    if not rows:
        where = f"{schema}.{table}" if schema else table
        _bad("federation.table_missing", f"数据源 {source} 中找不到表 {where} (或所选账号无权访问)")
    if schema:
        wanted = schema.lower()
        exact = [r for r in rows if str(r[0]).lower() == wanted]
        if exact:
            return exact[0]
        _bad("federation.table_missing", f"数据源 {source} 中找不到 schema {schema}")
    distinct = {(str(r[0]).lower(), str(r[1])) for r in rows}
    if len({s for s, _ in distinct}) == 1:
        return rows[0]
    if preferred:
        hit = [r for r in rows if str(r[0]).lower() == str(preferred).lower()]
        if hit:
            return hit[0]
    schemas = ", ".join(sorted({str(r[0]) for r in rows}))
    _bad("federation.table_ambiguous",
         f"数据源 {source} 有多个 schema 存在表 {table} ({schemas}), 请在 SQL 中写成 数据源.schema.表名")


def _resolve_attached(con, alias: str, cfg: dict, schema: Optional[str], table: str):
    sql = ("SELECT table_schema, table_name FROM information_schema.tables "
           "WHERE lower(table_catalog) = lower(?) AND lower(table_name) = lower(?)")
    args: list[Any] = [alias, table]
    if schema:
        sql += " AND lower(table_schema) = lower(?)"
        args.append(schema)
    sql += " ORDER BY 1, 2"
    rows = con.execute(sql, args).fetchall()
    rows = [r for r in rows if str(r[0]).lower() not in SYSTEM_SCHEMAS]
    preferred = cfg.get("database") if _type_info(cfg) == "mysql" else "public"
    return _pick(rows, preferred, alias, table, schema)


# ---------------------------------------------------------------- 抽取
def _resolve_source_table(conn, cfg: dict, schema: Optional[str], table: str):
    typ = _type_info(cfg)
    with conn.cursor() as cur:
        if typ in ("postgresql", "kingbase"):
            sql = ("SELECT table_schema, table_name FROM information_schema.tables "
                   "WHERE lower(table_name) = lower(%s)")
            args: list[Any] = [table]
            if schema:
                sql += " AND lower(table_schema) = lower(%s)"
                args.append(schema)
            sql += " ORDER BY 1"
            cur.execute(sql, args)
            rows = [r for r in cur.fetchall() if str(r[0]).lower() not in SYSTEM_SCHEMAS]
        elif typ == "mysql":
            sql = ("SELECT table_schema, table_name FROM information_schema.tables "
                   "WHERE lower(table_name) = lower(%s) AND table_schema = DATABASE()")
            cur.execute(sql, [table])
            rows = list(cur.fetchall())
        elif typ == "dameng":
            lit = table.replace("'", "''")
            sql = (f"SELECT OWNER, TABLE_NAME FROM ALL_TABLES WHERE UPPER(TABLE_NAME) = UPPER('{lit}')"
                   f" UNION ALL SELECT OWNER, VIEW_NAME FROM ALL_VIEWS WHERE UPPER(VIEW_NAME) = UPPER('{lit}')")
            if schema:
                lit_s = schema.replace("'", "''")
                sql = f"SELECT * FROM ({sql}) WHERE UPPER(OWNER) = UPPER('{lit_s}')"
            cur.execute(sql)
            rows = list(cur.fetchall())
        elif typ == "neo4j":
            cur.execute("CALL db.labels() YIELD label RETURN label")
            found: list[Any] = [("graph", r[0]) for r in cur.fetchall()]
            cur.execute("CALL db.relationshipTypes() YIELD relationshipType RETURN relationshipType")
            found += [("graph", f"edge_{r[0]}") for r in cur.fetchall()]
            rows = [r for r in found if str(r[1]).lower() == str(table).lower()]
        else:
            _bad("federation.source_unsupported", f"{typ} 不支持抽取")
    preferred = (cfg.get("database") if typ == "mysql"
                 else "graph" if typ == "neo4j"
                 else ("public" if typ in ("postgresql", "kingbase") else None))
    return _pick(rows, preferred, cfg.get("_code", typ), table, schema)


def _duck_type(values: list[Any]) -> str:
    vals = [v for v in values if v is not None]
    if not vals:
        return "VARCHAR"
    if all(isinstance(v, bool) for v in vals):
        return "BOOLEAN"
    if all(isinstance(v, int) and not isinstance(v, bool) for v in vals):
        return "BIGINT"
    if all(isinstance(v, decimal.Decimal) for v in vals):
        return "DECIMAL(38,12)"
    if all(isinstance(v, (int, float, decimal.Decimal)) and not isinstance(v, bool) for v in vals):
        return "DOUBLE"
    if all(isinstance(v, dt.datetime) for v in vals):
        return "TIMESTAMP"
    if all(isinstance(v, dt.date) and not isinstance(v, dt.datetime) for v in vals):
        return "DATE"
    if all(isinstance(v, dt.time) for v in vals):
        return "TIME"
    if all(isinstance(v, (bytes, bytearray, memoryview)) for v in vals):
        return "BLOB"
    return "VARCHAR"


def _cell(v: Any) -> Any:
    if v is None or isinstance(v, (str, int, float, bool, bytes, bytearray, decimal.Decimal,
                                   dt.date, dt.datetime, dt.time)):
        return v
    if isinstance(v, (dict, list, tuple)):
        return json.dumps(v, ensure_ascii=False, default=str)
    return str(v)


def _write_table(con, local: str, cols: list[str], rows: list[Sequence[Any]]):
    """按实际值推断列类型, 把抽取到的行落成 DuckDB 本地表。"""
    types = [_duck_type([r[i] for r in rows]) for i in range(len(cols))]
    cols_sql = ", ".join(f"{_q(c)} {t}" for c, t in zip(cols, types))
    con.execute(f"CREATE OR REPLACE TABLE {_q(local)} ({cols_sql})")
    if rows:
        insert = f"INSERT INTO {_q(local)} VALUES ({', '.join(['?'] * len(cols))})"
        for i in range(0, len(rows), 2000):
            con.executemany(insert, [[_cell(v) for v in r] for r in rows[i:i + 2000]])


def _materialize(con, conns, code: str, cfg: dict, refs: list[tuple[Optional[str], str]],
                 timeout_ms: int) -> tuple[dict, list[str], list[dict]]:
    typ = _type_info(cfg)
    dialect = "mysql" if typ == "mysql" else "postgres"
    conn = conns.open(cfg, timeout_ms)
    mapping: dict[tuple[str, Optional[str], str], str] = {}
    warnings: list[str] = []
    tables: list[dict] = []
    try:
        for schema, table in refs:
            actual_schema, actual_table = _resolve_source_table(conn, {**cfg, "_code": code}, schema, table)
            from sqlglot import exp
            select_sql = exp.select("*").from_(
                exp.table_(actual_table, db=actual_schema, quoted=True)).limit(ROW_CAP + 1).sql(dialect)
            with conn.cursor() as cur:
                cur.execute(select_sql)
                cols = [d[0] for d in cur.description]
                rows = cur.fetchmany(ROW_CAP + 1)
            truncated = len(rows) > ROW_CAP
            rows = rows[:ROW_CAP]
            local = fsql.local_name(code, str(actual_schema), str(actual_table))
            mapping[(code, schema.lower() if schema else None, table.lower())] = local
            _write_table(con, local, cols, rows)
            tables.append({"schema": actual_schema, "table": actual_table, "rows": len(rows), "truncated": truncated})
            if truncated:
                warnings.append(f"表 {code}.{actual_schema}.{actual_table} 超过 {ROW_CAP} 行, 已截断, 联邦结果可能不完整")
    finally:
        conn.close()
    return mapping, warnings, tables


# ---------------------------------------------------------------- 图谱投影抽取
def _graph_cypher(table: str, cap: int) -> tuple[str, list[str]]:
    """节点标签 / edge_ 关系类型 → 取数 Cypher 与标识列名 (属性列在最后单独返回)。"""
    def q(name: str) -> str:
        return "`" + name.replace("`", "``") + "`"
    if str(table).startswith("edge_"):
        rt = q(str(table)[len("edge_"):])
        head = ["rel_id", "start_id", "end_id", "start_label", "end_label"]
        return (f"MATCH (a)-[r:{rt}]->(b) RETURN elementId(r), elementId(a), elementId(b), "
                f"labels(a)[0], labels(b)[0], properties(r) LIMIT {cap}", head)
    lb = q(str(table))
    return (f"MATCH (n:{lb}) RETURN elementId(n), labels(n), properties(n) LIMIT {cap}",
            ["node_id", "labels"])


def _materialize_graph(con, conns, code: str, cfg: dict, refs: list[tuple[Optional[str], str]],
                       timeout_ms: int) -> tuple[dict, list[str], list[dict]]:
    """图谱数据落进 DuckDB: 一行 = 一个节点或一条关系, 列 = 标识列 + 采样到的属性键。"""
    conn = conns.open(cfg, timeout_ms)
    mapping: dict[tuple[str, Optional[str], str], str] = {}
    warnings: list[str] = []
    tables: list[dict] = []
    try:
        for schema, table in refs:
            actual_schema, actual_table = _resolve_source_table(conn, {**cfg, "_code": code}, schema, table)
            cypher, head = _graph_cypher(str(actual_table), ROW_CAP + 1)
            with conn.cursor() as cur:
                cur.execute(cypher)
                recs = [list(r) for r in cur.fetchall()]
            truncated = len(recs) > ROW_CAP
            recs = recs[:ROW_CAP]
            props: list[str] = []
            for r in recs:
                for k in (r[-1] or {}):
                    if k not in head and k not in props:
                        props.append(k)
            cols = head + props
            rows = [list(r[:-1]) + [(r[-1] or {}).get(k) for k in props] for r in recs]
            local = fsql.local_name(code, str(actual_schema), str(actual_table))
            mapping[(code, schema.lower() if schema else None, table.lower())] = local
            _write_table(con, local, cols, rows)
            tables.append({"schema": actual_schema, "table": actual_table, "rows": len(rows),
                           "truncated": truncated,
                           "kind": "relationship" if str(actual_table).startswith("edge_") else "node_label"})
            if truncated:
                warnings.append(f"图谱 {code}.{actual_schema}.{actual_table} 超过 {ROW_CAP} 行, 已截断, 联邦结果可能不完整")
    finally:
        conn.close()
    return mapping, warnings, tables


# ---------------------------------------------------------------- 结果
def _norm(v: Any) -> Any:
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, dt.datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, dt.time):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).decode("utf-8", "replace")
    if isinstance(v, (dt.timedelta,)):
        return str(v)
    return v


def _timeout(con, timeout_ms: int, expired: threading.Event):
    def interrupt():
        expired.set()
        con.interrupt()

    timer = threading.Timer(max(0.2, timeout_ms / 1000.0), interrupt)
    timer.daemon = True
    timer.start()
    return timer


def _drop_local_views(con, code: str):
    try:
        views = con.execute("SELECT view_name FROM duckdb_views() WHERE database_name = 'memory'").fetchall()
    except Exception:  # noqa: BLE001
        return
    prefix = code.lower() + "__"
    for (name,) in views:
        if str(name).lower().startswith(prefix):
            try:
                con.execute(f"DROP VIEW {_q(name)}")
            except Exception:  # noqa: BLE001
                pass


def _policy_for(policies: list[dict], source: str, schema: Optional[str], table: str) -> list[dict]:
    """Return physical-table policies matching one SQL table reference.

    Core resolves semantic dimensions before calling the AI plane, so this layer only
    deals with concrete source/schema/table/column names.  A policy with no schema
    intentionally applies to every schema containing that table.
    """
    source_l = source.lower()
    schema_l = schema.lower() if schema else None
    table_l = table.lower()
    out = []
    for policy in policies or []:
        p_source = str(policy.get("source") or "").lower()
        p_schema = str(policy.get("schema") or "").lower() or None
        p_table = str(policy.get("table") or "").lower()
        if p_source == source_l and p_table == table_l and (p_schema is None or p_schema == schema_l):
            out.append(policy)
    return out


def _secure_mapping(con, mapping: dict, policies: Optional[list[dict]]) -> tuple[dict, list[dict]]:
    """Wrap local source tables with fail-closed row filters and column rules."""
    secured = dict(mapping)
    applied: list[dict] = []
    matched_policy_ids: set[str] = set()
    for (source, schema, table), local in mapping.items():
        rules = _policy_for(policies or [], source, schema, table)
        if not rules:
            continue
        description = con.execute(f"DESCRIBE SELECT * FROM {_q(local)}").fetchall()
        actual = {str(row[0]).lower(): str(row[0]) for row in description}
        denied: set[str] = set()
        masked: set[str] = set()
        predicates: list[str] = []
        summary = {"source": source, "schema": schema, "table": table,
                   "row_filters": 0, "masked": [], "denied": []}
        for rule in rules:
            matched_policy_ids.add(str(rule.get("policy_id") or rule.get("ref") or id(rule)))
            column = str(rule.get("column") or "")
            physical = actual.get(column.lower())
            if not physical:
                _bad("federation.policy_column_missing",
                     f"安全策略字段 {source}.{table}.{column} 不存在，已拒绝执行")
            kind = str(rule.get("kind") or "row")
            if kind == "row":
                values = rule.get("values") or []
                if not values:
                    _bad("federation.policy_empty",
                         f"{source}.{table}.{column} 的行级权限没有可用范围，已拒绝执行")
                literals = ", ".join(exp.convert(v).sql(dialect="duckdb") for v in values)
                predicates.append(f"{_q(physical)} IN ({literals})")
                summary["row_filters"] += 1
            elif kind == "column":
                mode = str(rule.get("mode") or "deny").lower()
                if mode == "deny":
                    denied.add(physical.lower())
                    summary["denied"].append(physical)
                elif mode == "mask":
                    masked.add(physical.lower())
                    summary["masked"].append(physical)
                elif mode != "allow":
                    _bad("federation.policy_mode", f"未知列级策略模式 {mode}")
        projections = []
        for row in description:
            name = str(row[0])
            if name.lower() in denied:
                continue
            if name.lower() in masked:
                projections.append(
                    f"CASE WHEN {_q(name)} IS NULL THEN NULL ELSE '***' END AS {_q(name)}")
            else:
                projections.append(_q(name))
        if not projections:
            _bad("federation.policy_all_columns_denied",
                 f"安全策略禁止访问 {source}.{table} 的全部字段，已拒绝执行")
        secure = f"{local}__secured"
        where = " WHERE " + " AND ".join(f"({p})" for p in predicates) if predicates else ""
        con.execute(f"CREATE OR REPLACE VIEW {_q(secure)} AS SELECT {', '.join(projections)} "
                    f"FROM {_q(local)}{where}")
        secured[(source, schema, table)] = secure
        applied.append(summary)
    queried_sources = {key[0].lower() for key in mapping}
    for rule in policies or []:
        rule_id = str(rule.get("policy_id") or rule.get("ref") or id(rule))
        if (rule.get("kind") == "row" and rule.get("required", True)
                and str(rule.get("source") or "").lower() in queried_sources
                and rule_id not in matched_policy_ids):
            _bad("federation.policy_unresolved",
                 f"行级策略 {rule.get('ref') or rule_id} 无法映射到本次查询，已拒绝执行")
    return secured, applied


def validate(conns, sql_text: str, sources: Optional[list[str]]) -> dict:
    parsed = fsql.parse(sql_text)
    resolved = _source_codes(conns, parsed, sources)
    return {
        **fsql.describe(parsed),
        "sources": [
            {"code": code,
             "type": resolved[code]["cfg"].get("type"),
             "label": resolved[code]["spec"].label,
             "tables": [{"schema": s, "table": t}
                        for s, t in sorted(parsed.refs[code], key=lambda x: (x[0] or "", x[1]))]}
            for code in sorted(resolved)
        ],
    }


def query(conns, sql_text: str, sources: Optional[list[str]], params: Optional[dict] = None,
          limit: int = 200, timeout_ms: int = 30000, mode: Optional[str] = None,
          policies: Optional[list[dict]] = None, offset: int = 0,
          sort_by: Optional[str] = None, sort_order: str = "asc") -> dict:
    t0 = time.monotonic()
    parsed = fsql.parse(sql_text)
    resolved = _source_codes(conns, parsed, sources)
    bind = fsql.check_params(parsed, params)
    lim = max(1, min(int(limit), 5000))
    timeout = max(500, min(int(timeout_ms), 120000))
    mode = (mode or os.environ.get("ASKDATA_FEDERATION_MODE") or "auto").lower()
    if mode not in ("auto", "attach", "materialize"):
        _bad("federation.mode", f"未知联邦模式 {mode}")

    con = duckdb.connect(database=":memory:")
    expired = threading.Event()
    timer = _timeout(con, timeout, expired)
    sources_info: list[dict] = []
    warnings: list[str] = []
    mapping: dict[tuple[str, Optional[str], str], str] = {}
    try:
        for setting in ("SET threads=2", "SET memory_limit='1GB'", "SET preserve_insertion_order=false"):
            try:
                con.execute(setting)
            except Exception:  # noqa: BLE001
                pass

        for code in sorted(parsed.sources):
            if expired.is_set():
                _bad("federation.timeout", f"查询超过 {timeout} ms, 已中断")
            cfg = resolved[code]["cfg"]
            typ = _type_info(cfg)
            refs = sorted(parsed.refs[code], key=lambda x: (x[0] or "", x[1]))
            used_mode = "materialize"
            src_tables: list[dict] = []
            if mode != "materialize" and typ in ATTACH_TYPES:
                try:
                    _attach(con, code, cfg)
                    defs = []
                    for schema, table in refs:
                        actual_schema, actual_table = _resolve_attached(con, code, cfg, schema, table)
                        local = fsql.local_name(code, str(actual_schema), str(actual_table))
                        defs.append((schema, table, actual_schema, actual_table, local))
                    for schema, table, actual_schema, actual_table, local in defs:
                        con.execute(f"CREATE OR REPLACE VIEW {_q(local)} AS SELECT * FROM "
                                    f"{_q(code)}.{_q(str(actual_schema))}.{_q(str(actual_table))}")
                        mapping[(code, schema.lower() if schema else None, table.lower())] = local
                        src_tables.append({"schema": actual_schema, "table": actual_table})
                    used_mode = "attach"
                except FederationError:
                    raise
                except Exception as e:  # noqa: BLE001  直连失败 (驱动/协议/权限) → 抽取
                    if expired.is_set():
                        _bad("federation.timeout", f"查询超过 {timeout} ms, 已中断")
                    _drop_local_views(con, code)
                    try:
                        con.execute(f"DETACH {_q(code)}")
                    except Exception:  # noqa: BLE001
                        pass
                    if mode == "attach":
                        _bad("federation.attach_failed", f"数据源 {code} 无法直连: {str(e).splitlines()[0]}")
                    warnings.append(f"数据源 {code} 无法直连联邦 ({str(e).splitlines()[0][:160]}), 已改为抽取参与计算")
            if used_mode == "materialize":
                fetch = _materialize_graph if resolved[code]["spec"].kind == "graph" else _materialize
                try:
                    remaining = max(1, timeout - int((time.monotonic() - t0) * 1000))
                    m, w, tables = fetch(con, conns, code, cfg, refs, remaining)
                except FederationError:
                    raise
                except ExecutionError as e:
                    if expired.is_set():
                        _bad("federation.timeout", f"查询超过 {timeout} ms, 已中断")
                    _bad(e.code, f"数据源 {code} 抽取失败: {e.message}")
                except Exception as e:  # noqa: BLE001
                    if expired.is_set():
                        _bad("federation.timeout", f"查询超过 {timeout} ms, 已中断")
                    _bad("federation.materialize_failed",
                         f"数据源 {code} 抽取失败: {str(e).splitlines()[0] if str(e).strip() else type(e).__name__}")
                mapping.update(m)
                warnings.extend(w)
                src_tables = tables
            sources_info.append({"code": code, "type": typ, "mode": used_mode, "tables": src_tables})

        if expired.is_set():
            _bad("federation.timeout", f"查询超过 {timeout} ms, 已中断")
        mapping, policy_applied = _secure_mapping(con, mapping, policies)
        final_sql = fsql.wrap_limit(fsql.rewrite(parsed, mapping), lim, offset, sort_by, sort_order)
        try:
            cur = con.execute(final_sql, bind)
            description = [(d[0], str(d[1])) for d in cur.description]
            raw = cur.fetchmany(lim + 1)
        except duckdb.InterruptException:
            _bad("federation.timeout", f"查询超过 {timeout} ms, 已中断")
        except duckdb.Error as e:
            if expired.is_set():
                _bad("federation.timeout", f"查询超过 {timeout} ms, 已中断")
            _bad("federation.sql_failed", str(e).splitlines()[0] if str(e).strip() else type(e).__name__)

        if expired.is_set():
            _bad("federation.timeout", f"查询超过 {timeout} ms, 已中断")
        truncated = len(raw) > lim
        raw = raw[:lim]
        return {
            "columns": [{"name": n, "type": t} for n, t in description],
            "rows": [[_norm(v) for v in r] for r in raw],
            "row_count": len(raw),
            "truncated": truncated,
            "offset": offset,
            "sort_by": sort_by,
            "sort_order": sort_order if sort_by else None,
            "elapsed_ms": int((time.monotonic() - t0) * 1000),
            "sources": sources_info,
            "params": sorted(parsed.params),
            "sql": final_sql,
            "warnings": warnings,
            "policy_applied": policy_applied,
        }
    except duckdb.InterruptException:
        _bad("federation.timeout", f"查询超过 {timeout} ms, 已中断")
    finally:
        timer.cancel()
        con.close()
