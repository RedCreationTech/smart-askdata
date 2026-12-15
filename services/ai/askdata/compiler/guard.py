"""SQL 级 Policy Guard (03 §6.2): 不信任编译器, 在执行前对最终 SQL 重新解析并检查。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

import sqlglot
from sqlglot import exp

from askdata.plan.models import Filter
from askdata.semantic.model import SemanticModel

FORBIDDEN_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Command,
    exp.Into, exp.Merge, exp.TruncateTable, exp.Grant, exp.Set, exp.Use, exp.Transaction,
    exp.Commit, exp.Rollback, exp.Copy, exp.LoadData,
)

ALLOWED_FUNCS = {
    # 聚合
    "SUM", "COUNT", "AVG", "MIN", "MAX",
    # 数学 / 条件
    "NULLIF", "COALESCE", "ABS", "ROUND", "CASE", "IF",
    # 时间
    "DATE_TRUNC", "DATE_FORMAT", "DATE_SUB", "DATE_ADD", "WEEKDAY", "YEAR", "QUARTER", "MONTH", "DAY",
    "MAKEDATE", "EXTRACT", "TIMESTAMP_TRUNC", "DATE", "TRUNC",
    # 字符串
    "CONCAT", "SUBSTRING", "LOWER", "UPPER", "TRIM", "LENGTH",
}


DENIED_FUNC_CLASSES = {"Sleep", "ReadCSV", "ReadParquet", "LoadData"}


class GuardViolation(Exception):
    def __init__(self, rule: str, message: str):
        super().__init__(f"[{rule}] {message}")
        self.rule = rule
        self.message = message


@dataclass
class GuardContext:
    allowed_tables: set[str]
    injected: list[tuple[str, str, frozenset, frozenset]]
    # (维度所在表, 列名, 策略作用范围内的表, 允许的值): 读取范围内任一表的查询块, 都必须 JOIN 维度表并在 WHERE 中用允许的值约束该列
    max_limit: int


def context_for(model: SemanticModel, base_datasets: Iterable[str], injected: list[Filter],
                max_limit: int) -> GuardContext:
    tables = set()
    for ds in base_datasets:
        for r in model.reachable(ds):
            src = model.datasets[r]["source"]
            if src.get("kind", "table") == "table":
                tables.add(src["table"].lower())
    inj = []
    for f in injected:
        dim = model.dimensions[f.ref]
        src = model.datasets[dim["dataset"]]["source"]
        if src.get("kind", "table") != "table":
            # 策略无法落到物理表时宁可拒绝查询, 也不能静默放行 (否则等于没脱敏)
            raise GuardViolation(
                "guard.policy_unsupported",
                f"权限策略维度 {f.ref} 所在数据集 {dim['dataset']} 不是物理表, 无法注入约束")
        scope = frozenset(model.datasets[d]["source"]["table"].lower() for d in model.datasets
                          if model.datasets[d]["source"].get("kind", "table") == "table"
                          and model.path(d, dim["dataset"]) is not None)
        cols = [c.name for c in sqlglot.parse_one(dim["expr"]).find_all(exp.Column)]
        for c in cols:
            inj.append((src["table"].lower(), c.lower(), scope, frozenset(str(v) for v in f.values)))
    return GuardContext(tables, inj, max_limit)


def check(sql: str, dialect: str, ctx: GuardContext, params: Optional[dict] = None) -> None:
    try:
        statements = sqlglot.parse(sql, read=dialect)
    except sqlglot.errors.ParseError as e:
        raise GuardViolation("parse", str(e)) from None
    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        raise GuardViolation("single_statement", f"只允许单条语句, 实际 {len(statements)} 条")
    root = statements[0]
    if not isinstance(root, (exp.Select, exp.Union)):
        raise GuardViolation("select_only", f"只允许 SELECT, 实际 {type(root).__name__}")
    for node in root.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise GuardViolation("forbidden_node", type(node).__name__)
        if isinstance(node, exp.Lock):
            raise GuardViolation("forbidden_node", "FOR UPDATE / LOCK")

    cte_names = {c.alias_or_name.lower() for c in root.find_all(exp.CTE)}

    # 表白名单
    for t in root.find_all(exp.Table):
        name = t.name.lower()
        if name in cte_names and not t.db:
            continue
        if name not in ctx.allowed_tables:
            raise GuardViolation("table_whitelist", f"表 {t.sql(dialect)} 不在允许范围")

    # 函数: sqlglot 识别的标准函数放行 (黑名单除外); 未识别的 (Anonymous) 必须在白名单中
    for f in root.find_all(exp.Func):
        if isinstance(f, exp.Anonymous):
            name = str(f.this).upper()
            if name not in ALLOWED_FUNCS:
                raise GuardViolation("function_whitelist", f"函数 {name} 不允许")
        elif type(f).__name__ in DENIED_FUNC_CLASSES:
            raise GuardViolation("function_whitelist", f"函数 {type(f).__name__} 不允许")

    # 最外层 LIMIT
    limit = root.args.get("limit")
    if limit is None:
        raise GuardViolation("limit", "缺少 LIMIT")
    try:
        n = int(limit.expression.name)
    except (AttributeError, ValueError):
        raise GuardViolation("limit", "LIMIT 必须为常量") from None
    if n > ctx.max_limit + 1:
        raise GuardViolation("limit", f"LIMIT {n} 超过上限 {ctx.max_limit}")

    # 注入过滤: 读取策略范围内表的每个查询块, 都必须约束维度列, 且取值不超出允许集合
    for table, column, scope, allowed in ctx.injected:
        for sel in root.find_all(exp.Select):
            if not any(_direct_table_aliases(sel, t) for t in scope):
                continue
            aliases = _direct_table_aliases(sel, table)
            where = sel.args.get("where")
            if not aliases or where is None or not _constrains(where, aliases, column, allowed, params):
                raise GuardViolation("injected_filter", f"查询块读取了受限数据但缺少数据权限条件 {table}.{column}")


def _direct_table_aliases(sel: exp.Select, table: str) -> set[str]:
    out = set()
    sources = []
    frm = sel.args.get("from_") or sel.args.get("from")      # sqlglot 版本差异
    if frm is not None:
        sources.append(frm.this)
    for j in sel.args.get("joins") or []:
        sources.append(j.this)
    for s in sources:
        if isinstance(s, exp.Table) and s.name.lower() == table:
            out.add((s.alias_or_name or s.name).lower())
    return out


def _constrains(where, aliases, column, allowed, params) -> bool:
    """WHERE 顶层 AND 链中存在 alias.column IN (...)/= 且所有值都在 allowed 内。"""
    for pred in _conjuncts(where.this if isinstance(where, exp.Where) else where):
        if isinstance(pred, exp.In):
            col, vals = pred.this, pred.expressions
        elif isinstance(pred, exp.EQ):
            col, vals = pred.left, [pred.right]
        else:
            continue
        if not (isinstance(col, exp.Column) and col.name.lower() == column and (col.table or "").lower() in aliases):
            continue
        resolved = []
        for v in vals:
            if isinstance(v, exp.Placeholder) and params is not None:
                resolved.append(str(params.get(v.name)))
            elif isinstance(v, exp.Literal):
                resolved.append(v.name)
            else:
                resolved = None
                break
        if resolved and set(resolved) <= allowed:
            return True
    return False


def _conjuncts(e: exp.Expression):
    if isinstance(e, exp.And):
        yield from _conjuncts(e.left)
        yield from _conjuncts(e.right)
    elif isinstance(e, exp.Paren):
        yield from _conjuncts(e.this)
    else:
        yield e
