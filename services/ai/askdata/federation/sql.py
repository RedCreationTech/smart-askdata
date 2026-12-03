"""联邦视图 SQL 的解析、白名单校验与重写。

视图 SQL 约定:
  * 单条 SELECT / WITH ... SELECT;
  * 每个表都要带数据源编码前缀: `erp.sales_order` 或 `erp.public.sales_order`;
  * 只用命名参数 `$name` / `:name` (值由 Core 以绑定参数传入);
  * 不允许 DDL/DML、文件函数、系统目录、ATTACH/COPY 等。

解析后:
    refs    {source_code: {(schema 或 None, table), ...}}
    params  {参数名}
重写把每个表换成 DuckDB 内存库里的本地名 (`erp__public__sales_order`), 由引擎负责创建
同名视图 (直连) 或表 (抽取), 因此用户 SQL 不依赖 DuckDB 的 catalog 解析细节。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

import sqlglot
from sqlglot import exp


class FederationError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]*$")

_FORBIDDEN = (
    exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Alter, exp.Command,
    exp.Attach, exp.Detach, exp.Copy, exp.Pragma, exp.Set, exp.Use, exp.Grant,
    exp.TruncateTable, exp.Merge, exp.Transaction, exp.Commit, exp.Rollback,
)

_BLOCKED_FUNCS = {
    "read_csv", "read_csv_auto", "read_json", "read_json_auto", "read_parquet", "read_text",
    "parquet_scan", "csv_scan", "json_scan", "glob", "getenv", "shell", "sniff_csv",
    "postgres_scan", "postgres_scan_pushdown", "mysql_scan", "sqlite_scan", "iceberg_scan",
    "duckdb_settings", "duckdb_databases", "duckdb_tables", "duckdb_views", "duckdb_columns",
    "duckdb_functions", "duckdb_extensions", "duckdb_schemas", "duckdb_types",
}


@dataclass
class Parsed:
    sql: str
    node: exp.Expression
    refs: dict[str, set[tuple[Optional[str], str]]] = field(default_factory=dict)
    params: set[str] = field(default_factory=set)

    @property
    def sources(self) -> set[str]:
        return set(self.refs)


def _bad(code: str, message: str):
    raise FederationError(code, message)


def _ident(name: str, what: str) -> str:
    if not name or not _IDENT.match(name):
        _bad("federation.identifier", f"{what}“{name}”不合法: 只允许字母、数字、下划线和 $#")
    return name


def parse(sql_text: str) -> Parsed:
    if not isinstance(sql_text, str) or not sql_text.strip():
        _bad("federation.sql_empty", "请填写视图 SQL")
    try:
        statements = sqlglot.parse(sql_text, read="duckdb")
    except sqlglot.errors.ParseError as e:
        first = str(e).splitlines()[0] if str(e).strip() else type(e).__name__
        _bad("federation.sql_syntax", f"SQL 无法解析: {first}")
    if len(statements) != 1:
        _bad("federation.sql_statements", "只允许一条 SELECT 语句")
    node = statements[0]
    if node is None or not isinstance(node, (exp.Query, exp.Subquery)):
        _bad("federation.sql_select", "只允许 SELECT 查询 (不支持 DDL/DML)")

    for n in node.walk():
        if isinstance(n, _FORBIDDEN):
            _bad("federation.sql_forbidden", f"视图 SQL 不允许 {type(n).__name__.upper()} 操作")
        if isinstance(n, exp.Into):
            _bad("federation.sql_forbidden", "视图 SQL 不允许 SELECT ... INTO")

    # 表值函数 (read_csv 等) 只能通过具名函数调用出现, 统一拒绝危险函数
    for n in node.find_all(exp.Anonymous):
        name = (n.name or "").lower()
        if name in _BLOCKED_FUNCS or name.startswith(("read_", "duckdb_", "postgres_scan", "mysql_scan")):
            _bad("federation.sql_function", f"视图 SQL 不允许调用 {name}()")

    ctes = {(c.alias_or_name or "").lower() for c in node.find_all(exp.CTE)}
    refs: dict[str, set[tuple[Optional[str], str]]] = {}
    for t in node.find_all(exp.Table):
        name = t.name or ""
        db = t.db or None
        catalog = t.catalog or None
        if not db and not catalog:
            if name.lower() in ctes:
                continue
            _bad("federation.source_prefix",
                 f"表“{name}”缺少数据源前缀, 请写成 数据源.表名 (如 erp.sales_order)")
        if catalog and not db:
            _bad("federation.source_prefix", f"表“{catalog}.{name}”缺少 schema, 请写成 数据源.schema.表名")
        source = (catalog or db or "").lower()
        schema = db if catalog else None
        _ident(source, "数据源编码")
        _ident(name, "表名")
        if schema:
            _ident(schema, "Schema")
        refs.setdefault(source, set()).add((schema, name))

    params: set[str] = set()
    for p in node.find_all(exp.Placeholder):
        name = p.this
        if not name or not isinstance(name, str):
            _bad("federation.param", "只支持命名参数, 如 $region 或 :region")
        _ident(name, "参数名")
        params.add(name)

    if not refs:
        _bad("federation.no_table", "视图 SQL 至少要引用一张带数据源前缀的表")
    return Parsed(sql=sql_text, node=node, refs=refs, params=params)


def local_name(source: str, schema: Optional[str], table: str) -> str:
    return f"{source}__{schema}__{table}" if schema else f"{source}__{table}"


def rewrite(parsed: Parsed, mapping: dict[tuple[str, Optional[str], str], str]) -> str:
    """按 (source, schema, table) → 本地名重写全部表引用, 并包装结果行数上限。"""
    def swap(n):
        if not isinstance(n, exp.Table):
            return n
        if not n.db and not n.catalog:
            return n                                   # CTE 引用
        source = (n.catalog or n.db or "").lower()
        schema = n.db if n.catalog else None
        key = (source, schema.lower() if schema else None, n.name.lower())
        local = mapping.get(key)
        if local is None:
            _bad("federation.table_unresolved", f"无法解析表 {source}.{n.name}")
        table = exp.to_table(local)
        if n.alias:
            table.set("alias", n.args.get("alias"))
        return table

    return parsed.node.copy().transform(swap).sql(dialect="duckdb")


def wrap_limit(sql: str, limit: int, offset: int = 0, sort_by: Optional[str] = None,
               sort_order: str = "asc") -> str:
    if not 0 <= offset <= 100000:
        _bad("federation.offset", "分页偏移量必须在 0 到 100000 之间")
    if sort_order not in ("asc", "desc"):
        _bad("federation.sort_order", "排序方向只能是 asc 或 desc")
    if sort_by is not None and (not sort_by.strip() or len(sort_by) > 128 or
                                any(ord(c) < 32 for c in sort_by)):
        _bad("federation.sort_by", "排序字段无效")
    if offset and not sort_by:
        _bad("federation.sort_required", "非首页查询必须指定稳定排序字段")
    node = sqlglot.parse_one(sql, read="duckdb")
    wrapped = exp.select("*").from_(exp.Subquery(this=node, alias=exp.TableAlias(
        this=exp.to_identifier("_federation")))).limit(int(limit) + 1)
    if sort_by:
        wrapped = wrapped.order_by(exp.Ordered(this=exp.column(sort_by, quoted=True),
                                                desc=sort_order == "desc"))
    if offset:
        wrapped = wrapped.offset(offset)
    return wrapped.sql(dialect="duckdb")


def check_params(parsed: Parsed, params: Optional[dict]) -> dict:
    params = params or {}
    provided = set(params)
    missing = parsed.params - provided
    extra = provided - parsed.params
    if missing:
        _bad("federation.param_missing", "缺少参数: " + ", ".join(sorted(missing)))
    if extra:
        _bad("federation.param_extra", "多传了 SQL 里没有的参数: " + ", ".join(sorted(extra)))
    for k, v in params.items():
        if isinstance(v, (dict, list)):
            _bad("federation.param", f"参数 {k} 只能是字符串、数字、布尔值或 null")
    return {k: v for k, v in params.items()}


def describe(parsed: Parsed) -> dict:
    return {
        "sql": parsed.sql,
        "params": sorted(parsed.params),
        "sources": [
            {"code": code,
             "tables": [{"schema": s, "table": t} for s, t in sorted(refs, key=lambda x: (x[0] or "", x[1]))]}
            for code, refs in sorted(parsed.refs.items())
        ],
    }
