"""QueryPlan → SQL 编译器 (docs/design/03-query-pipeline.md §5)。

完全确定性: 同一 (计划, 语义快照, as_of, 注入过滤) 必得同一 SQL。所有值走绑定参数。

结构 (metric_query):
    WITH g1 AS (...原子指标组 × 当前区间...),
         g1_prev AS (...同组 × 对比区间...),      -- 仅 yoy/mom/pop
         u AS (SELECT ... FROM g1 UNION ALL ...),  -- 多个组时按维度键合并 (两种方言都支持, 替代 FULL JOIN)
         agg AS (SELECT dims, MAX(m1), ... FROM u GROUP BY dims)
    SELECT dims, <指标/比率/对比/占比表达式> FROM agg [WHERE having] ORDER BY ... LIMIT n+1
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional

import sqlglot
from sqlglot import exp

from askdata.plan.models import Filter, QueryPlan
from askdata.plan import timeutil
from askdata.semantic.model import SemanticError, SemanticModel, derived_refs

AGG = {"sum": "SUM", "count": "COUNT", "avg": "AVG", "min": "MIN", "max": "MAX"}


def _agg_type(agg: str) -> exp.DataType:
    # UNION ALL 中若某列只出现在第 3+ 个分支, 前面的裸 NULL 会被 PG 先推成 text 再报类型冲突, 统一显式转换
    return exp.DataType(this=exp.DataType.Type.BIGINT if agg in ("count", "count_distinct") else exp.DataType.Type.DOUBLE)

TIME_BUCKET = {
    "postgres": {
        "day": "CAST({c} AS DATE)",
        "week": "CAST(DATE_TRUNC('week', {c}) AS DATE)",
        "month": "CAST(DATE_TRUNC('month', {c}) AS DATE)",
        "quarter": "CAST(DATE_TRUNC('quarter', {c}) AS DATE)",
        "year": "CAST(DATE_TRUNC('year', {c}) AS DATE)",
    },
    "mysql": {
        "day": "CAST({c} AS DATE)",
        "week": "DATE_SUB(CAST({c} AS DATE), INTERVAL WEEKDAY({c}) DAY)",
        "month": "CAST(DATE_FORMAT({c}, '%Y-%m-01') AS DATE)",
        "quarter": "MAKEDATE(YEAR({c}), 1) + INTERVAL (QUARTER({c}) - 1) QUARTER",
        "year": "CAST(DATE_FORMAT({c}, '%Y-01-01') AS DATE)",
    },
    "dameng": {
        "day": "CAST(TRUNC({c}, 'DD') AS DATE)",
        "week": "CAST(TRUNC({c}, 'IW') AS DATE)",
        "month": "CAST(TRUNC({c}, 'MM') AS DATE)",
        "quarter": "CAST(TRUNC({c}, 'Q') AS DATE)",
        "year": "CAST(TRUNC({c}, 'YYYY') AS DATE)",
    },
}


class CompileError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Column:
    name: str
    ref: str
    kind: str                     # dimension | time | metric | compare
    label: str
    compare: Optional[str] = None  # prev | yoy_pct | mom_pct | pop_pct | share
    format: Optional[dict] = None
    value_labels: Optional[dict] = None

    def to_dict(self) -> dict:
        d = {"name": self.name, "ref": self.ref, "kind": self.kind, "label": self.label}
        if self.compare:
            d["compare"] = self.compare
        if self.format:
            d["format"] = self.format
        return d


@dataclass
class Compiled:
    sql: str                      # 展示用, 参数为 :pN
    driver_sql: str               # 驱动用, 参数为 %(pN)s
    params: dict[str, Any]
    dialect: str
    datasource: str
    columns: list[Column]
    limit: int                    # 计划中的 limit (SQL 中为 limit+1, 用于判断截断)
    windows: dict[str, list[str]] = field(default_factory=dict)
    tables: set[str] = field(default_factory=set)

    def to_dict(self) -> dict:
        return {"sql": self.sql, "params": {k: _jsonable(v) for k, v in self.params.items()},
                "dialect": self.dialect, "datasource": self.datasource,
                "columns": [c.to_dict() for c in self.columns], "limit": self.limit,
                "windows": self.windows}


def _jsonable(v):
    return v.isoformat() if isinstance(v, (dt.date, dt.datetime)) else v


class _Params:
    def __init__(self):
        self.values: dict[str, Any] = {}

    def add(self, v: Any) -> exp.Expression:
        name = f"p{len(self.values) + 1}"
        self.values[name] = v
        return exp.Placeholder(this=name)


def short(ref: str) -> str:
    return ref.split(".", 1)[1]


# =============================================================================
class Compiler:
    def __init__(self, model: SemanticModel):
        self.m = model
        self.datasource = None
        self.dialect = "postgres"
        self.bucket_dialect = "postgres"
        self.qualify_schema = True
        self.quote_identifiers = False
        self.tables: set[str] = set()

    # ---------------------------------------------------------------- entry
    def compile(self, plan: QueryPlan, as_of: dt.date,
                injected: Optional[list[Filter]] = None) -> Compiled:
        injected = list(injected or [])
        if plan.intent == "metric_query":
            return self._metric_query(plan, as_of, injected)
        if plan.intent == "detail_query":
            return self._detail_query(plan, as_of, injected)
        raise CompileError("compile.intent", f"intent={plan.intent} 不需要编译")

    # ---------------------------------------------------------------- helpers
    def _alias(self, ds_ref: str) -> str:
        return short(ds_ref)

    def _table(self, ds_ref: str) -> exp.Expression:
        src = self.m.datasets[ds_ref]["source"]
        kind = src.get("kind", "table")
        if kind == "graph_node":
            # 图谱投影数据集物理上是 Neo4j 节点标签, 只能由跨源联邦引擎物化后查询
            raise CompileError(
                "compile.graph_dataset",
                f"数据集 {ds_ref} 是图谱投影 (节点标签 {src.get('label')}), 请通过跨源逻辑视图查询, 不支持单源问数编译")
        if kind != "table":
            sub = sqlglot.parse_one(src["sql"], read=self.dialect)
            return exp.Subquery(this=sub, alias=exp.TableAlias(this=exp.to_identifier(self._alias(ds_ref))))
        self.tables.add(src["table"])
        return exp.alias_(exp.table_(src["table"], db=src.get("schema") if self.qualify_schema else None),
                          self._alias(ds_ref), table=True)

    def _expr(self, ds_ref: str, text: str) -> exp.Expression:
        """解析语义层中的 ANSI 表达式, 并把列限定到数据集别名。"""
        try:
            node = sqlglot.parse_one(text)
        except sqlglot.errors.ParseError as e:
            raise CompileError("model.expr_invalid", f"表达式无法解析: {text} ({str(e).splitlines()[0]})") from None
        bad = node.find(exp.Select, exp.Subquery, exp.Window, exp.Command, exp.Star)
        if bad is not None:
            raise CompileError("model.expr_forbidden", f"表达式中不允许 {type(bad).__name__}: {text}")
        alias = self._alias(ds_ref)

        def qualify(n):
            if isinstance(n, exp.Column) and not n.table:
                return exp.column(n.name, table=alias)
            return n
        return node.transform(qualify)

    def _dim_expr(self, dim_ref: str) -> exp.Expression:
        d = self.m.dimensions[dim_ref]
        return self._expr(d["dataset"], d["expr"])

    def _bucket(self, col: exp.Expression, grain: str) -> exp.Expression:
        tpl = TIME_BUCKET[self.bucket_dialect][grain]
        return sqlglot.parse_one(tpl.format(c=col.sql(self.dialect)), read=self.dialect)

    def _cond(self, f: Filter, params: _Params) -> exp.Expression:
        col = self._dim_expr(f.ref)
        if self.m.dimensions[f.ref]["type"] == "boolean" and not isinstance(col, exp.Column):
            col = exp.Paren(this=col)
        vals = [params.add(v) for v in f.values]
        op = f.op
        if op == "=":
            return exp.EQ(this=col, expression=vals[0])
        if op == "!=":
            return exp.NEQ(this=col, expression=vals[0])
        if op == "in":
            return exp.In(this=col, expressions=vals)
        if op == "not_in":
            return exp.Not(this=exp.In(this=col, expressions=vals))
        if op in (">", ">=", "<", "<="):
            cls = {">": exp.GT, ">=": exp.GTE, "<": exp.LT, "<=": exp.LTE}[op]
            return cls(this=col, expression=vals[0])
        if op == "between":
            return exp.Between(this=col, low=vals[0], high=vals[1])
        if op == "like":
            return exp.Like(this=col, expression=vals[0])
        if op == "is_null":
            return exp.Is(this=col, expression=exp.Null())
        if op == "not_null":
            return exp.Not(this=exp.Is(this=col, expression=exp.Null()))
        raise CompileError("compile.op", f"不支持的操作符 {op}")

    def _joins(self, base: str, needed: list[str]) -> list:
        """从 base 出发到所有 needed 数据集的 JOIN 边 (去重, 保持拓扑顺序)。"""
        edges, reached = [], {base}
        for ds in needed:
            path = self.m.path(base, ds)
            if path is None:
                raise CompileError("plan.dimension_not_allowed",
                                   f"{self.m.label(ds)} 无法从 {self.m.label(base)} 到达")
            for e in path:
                if e.dst not in reached:
                    reached.add(e.dst)
                    edges.append(e)
        return edges

    def _from_with_joins(self, base: str, needed: list[str]) -> exp.Select:
        sel = exp.select().from_(self._table(base))
        for e in self._joins(base, needed):
            on = exp.and_(*[
                exp.EQ(this=exp.column(a, table=self._alias(e.src)), expression=exp.column(b, table=self._alias(e.dst)))
                for a, b in e.on])
            sel = sel.join(self._table(e.dst), on=on)
        return sel

    def _init(self, datasource: str):
        self.datasource = datasource
        self.dialect = self.m.dialect_of(datasource)
        self.qualify_schema = self.dialect == "postgres"
        # 达梦演示库的表名是小写建表时加引号保留的, 不加引号会被折叠成大写找不到对象, 所以整句加引号输出。
        self.quote_identifiers = self.m.datasources.get(datasource, {}).get("type") == "dameng"
        self.bucket_dialect = "dameng" if self.m.datasources.get(datasource, {}).get("type") == "dameng" else self.dialect
        self.tables: set[str] = set()

    # ---------------------------------------------------------------- metric query
    def _metric_query(self, plan: QueryPlan, as_of: dt.date, injected: list[Filter]) -> Compiled:
        m = self.m
        metric_refs = [x.ref for x in plan.metrics]
        dim_refs = [x.ref for x in plan.dimensions]
        atomics: list[str] = []
        for r in metric_refs:
            for a in m.atomic_metrics(r):
                if a not in atomics:
                    atomics.append(a)
        sources = {m.datasource_of_dataset(m.metric_dataset(a)) for a in atomics}
        if len(sources) != 1:
            raise CompileError("plan.multi_datasource", "MVP 只支持单数据源查询")
        self._init(sources.pop())
        params = _Params()

        # ---- 时间窗口
        window = timeutil.resolve(plan.time.range.model_dump(), as_of) if plan.time else None
        periods: list[tuple[str, Optional[tuple]]] = [("cur", window)]
        cmp_kind = next((c.type for c in plan.compare if c.type in ("yoy", "mom", "pop")), None)
        if cmp_kind:
            periods.append(("prev", timeutil.compare_window(cmp_kind, window, plan.time.range.model_dump())))
        grain = plan.time.grain if plan.time else None

        # ---- 分组: (数据集, 口径过滤, 时间维度)
        groups: dict[str, dict] = {}
        for a in atomics:
            md = m.metrics[a]
            tdim = (plan.time.dimension if plan.time and plan.time.dimension else m.metric_time_dimension(a))
            key = json.dumps([md["measure"]["dataset"], md.get("filters", []), tdim], sort_keys=True, ensure_ascii=False)
            groups.setdefault(key, {"dataset": md["measure"]["dataset"], "filters": md.get("filters", []),
                                    "tdim": tdim, "atomics": []})["atomics"].append(a)

        dim_alias = {d: short(d) for d in dim_refs}
        ctes: list[tuple[str, exp.Select, list[str]]] = []   # (name, select, metric columns)
        col_types: dict[str, exp.DataType] = {}
        for gi, g in enumerate(groups.values(), 1):
            for pname, win in periods:
                name = f"g{gi}" + ("" if pname == "cur" else "_prev")
                suffix = "" if pname == "cur" else "__prev"
                sel, cols, types = self._group_select(g, dim_refs, dim_alias, grain, win, plan.filters, injected, params, suffix)
                ctes.append((name, sel, cols))
                col_types.update(types)

        key_cols = [dim_alias[d] for d in dim_refs] + (["metric_time"] if grain else [])
        metric_cols = [c for _, _, cs in ctes for c in cs]

        # ---- 合并
        if len(ctes) == 1:
            base_name = ctes[0][0]
            with_list = [(ctes[0][0], ctes[0][1])]
        else:
            branches = []
            for name, _, cols in ctes:
                projections = [exp.column(k) for k in key_cols] + [
                    exp.column(c) if c in cols else exp.alias_(exp.Cast(this=exp.Null(), to=col_types[c]), c)
                    for c in metric_cols]
                branches.append(exp.select(*projections).from_(name))
            union = branches[0]
            for b in branches[1:]:
                union = exp.union(union, b, distinct=False)
            agg = exp.select(*[exp.column(k) for k in key_cols],
                             *[exp.alias_(exp.Max(this=exp.column(c)), c) for c in metric_cols]).from_("u")
            if key_cols:
                agg = agg.group_by(*[exp.column(k) for k in key_cols])
            with_list = [(n, s) for n, s, _ in ctes] + [("u", union), ("agg", agg)]
            base_name = "agg"

        # ---- 最终投影
        columns: list[Column] = []
        final: list[exp.Expression] = []
        for d in dim_refs:
            final.append(exp.column(dim_alias[d]))
            dd = m.dimensions[d]
            columns.append(Column(dim_alias[d], d, "dimension", dd["label"], value_labels=dd.get("value_labels")))
        if grain:
            final.append(exp.column("metric_time"))
            tref = plan.time.dimension or m.metric_time_dimension(atomics[0])
            columns.append(Column("metric_time", tref, "time", f"时间({grain})"))

        metric_exprs: dict[str, exp.Expression] = {}
        for r in metric_refs:
            md = m.metrics[r]
            cur = self._metric_expr(r, "")
            metric_exprs[r] = cur
            final.append(exp.alias_(cur, short(r)))
            columns.append(Column(short(r), r, "metric", md["label"], format=md.get("format")))
            if cmp_kind:
                prev = self._metric_expr(r, "__prev")
                final.append(exp.alias_(prev, f"{short(r)}__prev"))
                columns.append(Column(f"{short(r)}__prev", r, "compare", md["label"] + "(对比期)", compare="prev",
                                      format=md.get("format")))
                pct = exp.Div(this=exp.Mul(this=exp.Paren(this=exp.Sub(this=cur.copy(), expression=prev.copy())),
                                           expression=exp.Literal.number("1.0")),
                              expression=exp.Nullif(this=prev.copy(), expression=exp.Literal.number(0)))
                final.append(exp.alias_(pct, f"{short(r)}__{cmp_kind}_pct"))
                columns.append(Column(f"{short(r)}__{cmp_kind}_pct", r, "compare",
                                      {"yoy": "同比", "mom": "环比", "pop": "较上期"}[cmp_kind],
                                      compare=f"{cmp_kind}_pct", format={"unit": "%", "decimals": 1}))
            if any(c.type == "share" for c in plan.compare):
                share = exp.Div(this=exp.Mul(this=cur.copy(), expression=exp.Literal.number("1.0")),
                                expression=exp.Nullif(this=exp.Window(this=exp.Sum(this=cur.copy())),
                                                      expression=exp.Literal.number(0)))
                final.append(exp.alias_(share, f"{short(r)}__share"))
                columns.append(Column(f"{short(r)}__share", r, "compare", "占比", compare="share",
                                      format={"unit": "%", "decimals": 1}))

        query = exp.select(*final).from_(base_name)
        for n, s in with_list:
            query = query.with_(n, as_=s)

        # having
        for h in plan.having:
            cls = {"=": exp.EQ, "!=": exp.NEQ, ">": exp.GT, ">=": exp.GTE, "<": exp.LT, "<=": exp.LTE}[h.op]
            query = query.where(cls(this=metric_exprs[h.metric].copy(), expression=params.add(h.value)))

        # order by
        order = []
        for o in plan.order_by:
            if o.ref in metric_exprs:
                target = exp.column(short(o.ref))
            elif o.ref in dim_alias:
                target = exp.column(dim_alias[o.ref])
            else:                                    # 时间维度
                target = exp.column("metric_time")
            order.append(exp.Ordered(this=target, desc=o.dir == "desc", nulls_first=False))
        if not order:
            if grain:
                order.append(exp.Ordered(this=exp.column("metric_time"), desc=False, nulls_first=False))
            elif dim_refs:
                order.append(exp.Ordered(this=exp.column(short(metric_refs[0])), desc=True, nulls_first=False))
        used = {o.this.name for o in order}
        for k in key_cols:                           # 确定性: 维度键作为次级排序
            if k not in used:
                order.append(exp.Ordered(this=exp.column(k), desc=False, nulls_first=False))
        if order:
            query = query.order_by(*order)
        query = query.limit(plan.limit + 1)

        windows = {p: [w[0].isoformat(), w[1].isoformat()] for p, w in periods if w}
        return self._finish(query, params, columns, plan.limit, windows)

    def _group_select(self, g, dim_refs, dim_alias, grain, win, user_filters, injected, params, suffix):
        m = self.m
        base = g["dataset"]
        filters = [Filter(**f) for f in g["filters"]] + list(user_filters) + list(injected)
        needed = [m.dimensions[d]["dataset"] for d in dim_refs] + [m.dimensions[f.ref]["dataset"] for f in filters]
        if g["tdim"]:
            needed.append(m.dimensions[g["tdim"]]["dataset"])
        for f in injected:
            if m.path(base, m.dimensions[f.ref]["dataset"]) is None:
                raise CompileError("policy.unreachable",
                                   f"数据权限条件“{m.label(f.ref)}”无法作用于“{m.label(base)}”, 已拒绝执行")
        sel = self._from_with_joins(base, needed)
        projections = [exp.alias_(self._dim_expr(d), dim_alias[d]) for d in dim_refs]
        group_by = [self._dim_expr(d) for d in dim_refs]
        if grain:
            b = self._bucket(self._dim_expr(g["tdim"]), grain)
            projections.append(exp.alias_(b, "metric_time"))
            group_by.append(b.copy())
        cols = []
        types = {}
        for a in g["atomics"]:
            meas = m.metrics[a]["measure"]
            e = self._expr(meas["dataset"], meas["expr"])
            agg = meas["agg"]
            if agg == "count_distinct":
                ae = exp.Count(this=exp.Distinct(expressions=[e]))
            elif agg == "count":
                ae = exp.Count(this=e)
            elif agg in AGG:
                ae = exp.func(AGG[agg], e)
            else:
                raise CompileError("model.agg", f"不支持的聚合 {agg}")
            col = short(a) + suffix
            cols.append(col)
            types[col] = _agg_type(agg)
            projections.append(exp.alias_(exp.Cast(this=ae, to=types[col]), col))
        sel = sel.select(*projections)
        conds = [self._cond(f, params) for f in filters]
        if win and g["tdim"]:
            tcol = self._dim_expr(g["tdim"])
            conds.append(exp.GTE(this=tcol, expression=params.add(win[0])))
            conds.append(exp.LT(this=tcol.copy(), expression=params.add(win[1])))
        if conds:
            sel = sel.where(exp.and_(*conds))
        if group_by:
            sel = sel.group_by(*group_by)
        return sel, cols, types

    def _metric_expr(self, ref: str, suffix: str) -> exp.Expression:
        md = self.m.metrics[ref]
        if md["type"] == "simple":
            return exp.column(short(ref) + suffix)
        if md["type"] == "ratio":
            num = self._metric_expr(md["numerator"], suffix)
            den = self._metric_expr(md["denominator"], suffix)
            return exp.Div(this=exp.Mul(this=num, expression=exp.Literal.number("1.0")),
                           expression=exp.Nullif(this=den, expression=exp.Literal.number(0)))
        if md["type"] == "derived":
            text = md["expr"]
            node = sqlglot.parse_one(re.sub(r"\{metric\.([a-z0-9_]+)\}", r"__m_\1", text))
            return node.transform(lambda n: exp.Paren(this=self._metric_expr("metric." + n.name[4:], suffix))
                                  if isinstance(n, exp.Column) and n.name.startswith("__m_") else n)
        raise CompileError("model.metric_type", md["type"])

    # ---------------------------------------------------------------- detail query
    def _detail_query(self, plan: QueryPlan, as_of: dt.date, injected: list[Filter]) -> Compiled:
        m = self.m
        d = plan.detail
        self._init(m.datasource_of_dataset(d.entity))
        params = _Params()
        filters = list(plan.filters) + list(injected)
        tdim = (plan.time.dimension if plan.time and plan.time.dimension else m.datasets[d.entity].get("default_time_dimension"))
        needed = [m.dimensions[f]["dataset"] for f in d.fields] + [m.dimensions[f.ref]["dataset"] for f in filters]
        if tdim:
            needed.append(m.dimensions[tdim]["dataset"])
        for f in injected:
            if m.path(d.entity, m.dimensions[f.ref]["dataset"]) is None:
                raise CompileError("policy.unreachable", f"数据权限条件“{m.label(f.ref)}”无法作用于“{m.label(d.entity)}”")
        sel = self._from_with_joins(d.entity, needed)
        columns = []
        for f in d.fields:
            sel = sel.select(exp.alias_(self._dim_expr(f), short(f)))
            dd = m.dimensions[f]
            columns.append(Column(short(f), f, "dimension", dd["label"], value_labels=dd.get("value_labels")))
        conds = [self._cond(f, params) for f in filters]
        window = timeutil.resolve(plan.time.range.model_dump(), as_of) if plan.time else None
        if window and tdim:
            tcol = self._dim_expr(tdim)
            conds += [exp.GTE(this=tcol, expression=params.add(window[0])),
                      exp.LT(this=tcol.copy(), expression=params.add(window[1]))]
        if conds:
            sel = sel.where(exp.and_(*conds))
        order = []
        for o in plan.order_by:
            if o.ref in d.fields:
                order.append(exp.Ordered(this=exp.column(short(o.ref)), desc=o.dir == "desc", nulls_first=False))
        if not order and tdim:
            order.append(exp.Ordered(this=self._dim_expr(tdim), desc=False, nulls_first=False))
        if order:
            sel = sel.order_by(*order)
        limit = min(plan.limit, d.max_rows)
        sel = sel.limit(limit + 1)
        windows = {"cur": [window[0].isoformat(), window[1].isoformat()]} if window else {}
        return self._finish(sel, params, columns, limit, windows)

    # ---------------------------------------------------------------- output
    def _finish(self, query, params, columns, limit, windows) -> Compiled:
        display = query.sql(dialect=self.dialect, pretty=True, identify=self.quote_identifiers)
        if self.dialect == "postgres":        # sqlglot 在 PG 下把占位符渲染为 %(pN)s
            display = re.sub(r"%\((p\d+)\)s", r":\1", display)
        driver = display.replace("%", "%%")
        driver = re.sub(r":(p\d+)\b", r"%(\1)s", driver)
        return Compiled(display, driver, dict(params.values), self.dialect, self.datasource,
                        columns, limit, windows, set(self.tables))


def compile_plan(model: SemanticModel, plan: QueryPlan, as_of: dt.date, injected=None) -> Compiled:
    try:
        return Compiler(model).compile(plan, as_of, injected)
    except SemanticError as e:
        raise CompileError(e.code, e.message) from None
