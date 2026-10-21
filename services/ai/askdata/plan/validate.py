"""QueryPlan 校验规则 V1–V9 (02 §3)。Core 端 askdata.plan.validate 实现同一规则集。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from pydantic import ValidationError

from askdata.plan.models import QueryPlan
from askdata.semantic.model import SemanticError, SemanticModel


@dataclass
class PlanError:
    code: str
    message: str
    path: list[Any] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "path": self.path}


class PlanInvalid(Exception):
    def __init__(self, errors: list[PlanError]):
        super().__init__("; ".join(f"{e.code}: {e.message}" for e in errors))
        self.errors = errors


VALUE_OPS_ONE = {"=", "!=", ">", ">=", "<", "<=", "like"}


def parse_plan(data: dict) -> QueryPlan:
    """V1: 结构校验。"""
    try:
        return QueryPlan.model_validate(data)
    except ValidationError as e:
        raise PlanInvalid([
            PlanError("plan.schema", err["msg"], list(err["loc"])) for err in e.errors()
        ]) from None


def validate(plan: QueryPlan, model: SemanticModel,
             value_index: Optional[dict[str, set[str]]] = None) -> list[PlanError]:
    """V2–V9。返回错误列表 (空 = 通过)。value_index: dim_ref -> 存储值集合, 为 None 时跳过 V6 的值存在性检查。"""
    errs: list[PlanError] = []
    add = lambda code, msg, *path: errs.append(PlanError(code, msg, list(path)))  # noqa: E731

    if plan.intent == "clarify":
        if plan.clarify is None:
            add("plan.schema", "intent=clarify 需要 clarify 字段", "clarify")
        return errs
    if plan.intent == "reject":
        if plan.reject is None:
            add("plan.schema", "intent=reject 需要 reject 字段", "reject")
        return errs

    # ---- V2 引用存在
    refs = _all_refs(plan)
    for path, ref in refs:
        if not model.has_ref(ref):
            add("plan.unknown_ref", f"未知对象 {ref}", *path)
    if errs:
        return errs

    metric_refs = [m.ref for m in plan.metrics]
    dim_refs = [d.ref for d in plan.dimensions]
    for i, r in enumerate(metric_refs):
        if r not in model.metrics:
            add("plan.unknown_ref", f"{r} 不是指标", "metrics", i)
    for i, r in enumerate(dim_refs):
        if r not in model.dimensions:
            add("plan.unknown_ref", f"{r} 不是维度", "dimensions", i)
    for i, f in enumerate(plan.filters):
        if f.ref not in model.dimensions:
            add("plan.unknown_ref", f"过滤只能作用于维度: {f.ref}", "filters", i, "ref")
    if errs:
        return errs

    # ---- V3 基数
    if plan.intent == "metric_query":
        if not (1 <= len(metric_refs) <= 5):
            add("plan.cardinality", "metric_query 需要 1–5 个指标", "metrics")
        if len(dim_refs) > 4:
            add("plan.cardinality", "最多 4 个维度", "dimensions")
    if plan.intent == "detail_query":
        if plan.detail is None:
            add("plan.schema", "detail_query 需要 detail 字段", "detail")
            return errs
        ds = plan.detail.entity
        if ds not in model.datasets:
            add("plan.unknown_ref", f"未知数据集 {ds}", "detail", "entity")
            return errs
        for i, fr in enumerate(plan.detail.fields):
            if fr not in model.dimensions:
                add("plan.unknown_ref", f"明细字段必须是维度: {fr}", "detail", "fields", i)
            elif model.path(ds, model.dimensions[fr]["dataset"]) is None:
                add("plan.dimension_not_allowed", f"{model.label(fr)} 无法从 {model.label(ds)} 到达", "detail", "fields", i)
        for i, f in enumerate(plan.filters):
            if model.path(ds, model.dimensions[f.ref]["dataset"]) is None:
                add("plan.dimension_not_allowed", f"过滤 {model.label(f.ref)} 无法从 {model.label(ds)} 到达", "filters", i)
        _check_filters(plan, model, value_index, add)
        return errs

    # ---- V4 维度可达 / 允许; 单数据源
    for mi, m in enumerate(metric_refs):
        for di, d in enumerate(dim_refs):
            if not model.dimension_allowed(m, d):
                add("plan.dimension_not_allowed",
                    f"指标“{model.label(m)}”不支持按“{model.label(d)}”分析", "dimensions", di)
        for fi, f in enumerate(plan.filters):
            if not _reachable_for_all(model, m, f.ref):
                add("plan.dimension_not_allowed",
                    f"指标“{model.label(m)}”无法按“{model.label(f.ref)}”过滤", "filters", fi)
    sources = set()
    try:
        for m in metric_refs:
            for a in model.atomic_metrics(m):
                sources.add(model.datasource_of_dataset(model.metric_dataset(a)))
    except SemanticError as e:
        add(e.code, e.message, "metrics")
    if len(sources) > 1:
        add("plan.multi_datasource", "MVP 暂不支持跨数据源查询: " + ", ".join(sorted(sources)), "metrics")

    # ---- V5 时间维度
    if plan.time and plan.time.dimension:
        tdim = plan.time.dimension
        if tdim not in model.dimensions or model.dimensions[tdim]["type"] != "time":
            add("plan.time_conflict", f"{tdim} 不是时间维度", "time", "dimension")
        else:
            for m in metric_refs:
                if not _reachable_for_all(model, m, tdim):
                    add("plan.time_conflict", f"指标“{model.label(m)}”无法按“{model.label(tdim)}”过滤时间", "time", "dimension")
    for m in metric_refs:
        for a in model.atomic_metrics(m):
            if plan.time and plan.time.range.type != "all" and not model.metric_time_dimension(a) and not plan.time.dimension:
                add("plan.time_conflict", f"指标“{model.label(a)}”没有时间维度", "time")

    # ---- V6 过滤值
    _check_filters(plan, model, value_index, add)

    # ---- V7 对比
    for ci, c in enumerate(plan.compare):
        if c.type == "share":
            for m in metric_refs:
                if model.metrics[m].get("additivity", "additive") != "additive":
                    add("plan.compare_invalid", f"占比只适用于可加指标, “{model.label(m)}”不可加", "compare", ci)
        if c.type in ("yoy", "mom", "pop"):
            if plan.time is None or plan.time.range.type == "all":
                add("plan.compare_invalid", f"{c.type} 需要时间范围", "compare", ci)
            elif c.type == "mom" and plan.time.range.type not in ("relative", "to_date"):
                add("plan.compare_invalid", "环比只适用于相对时间范围", "compare", ci)
    if sum(1 for c in plan.compare if c.type in ("yoy", "mom", "pop")) > 1:
        add("plan.compare_invalid", "同比/环比/上期对比一次只能选一个", "compare")

    # ---- V8 limit
    for src in sources:
        cap = model.datasources.get(src, {}).get("max_rows", 50000)
        if plan.limit > cap:
            add("plan.limit", f"limit 超过数据源上限 {cap}", "limit")

    # ---- V9 时间粒度
    if plan.time and plan.time.grain:
        grain = plan.time.grain
        tdims = [plan.time.dimension] if plan.time.dimension else [
            model.metric_time_dimension(a) for m in metric_refs for a in model.atomic_metrics(m)]
        for td in tdims:
            grains = model.dimensions.get(td, {}).get("time_grains", [])
            if grain not in grains:
                add("plan.grain", f"“{model.label(td)}”不支持按 {grain} 汇总", "time", "grain")

    # ---- 排序 / having 引用必须出现在计划中
    allowed_order = set(metric_refs) | set(dim_refs)
    for oi, o in enumerate(plan.order_by):
        if o.ref not in allowed_order and not (plan.time and plan.time.grain and o.ref in _time_dims(plan, model)):
            add("plan.order_by", f"排序字段 {o.ref} 不在指标或维度中", "order_by", oi)
    for hi, h in enumerate(plan.having):
        if h.metric not in metric_refs:
            add("plan.having", f"having 指标 {h.metric} 不在指标中", "having", hi)
    return errs


def ensure_valid(plan: QueryPlan, model: SemanticModel, value_index=None) -> None:
    errs = validate(plan, model, value_index)
    if errs:
        raise PlanInvalid(errs)


# ---------------------------------------------------------------------------
def _time_dims(plan: QueryPlan, model: SemanticModel) -> set[str]:
    if plan.time and plan.time.dimension:
        return {plan.time.dimension}
    return {model.metric_time_dimension(a) for m in plan.metrics for a in model.atomic_metrics(m.ref)}


def _reachable_for_all(model: SemanticModel, metric_ref: str, dim_ref: str) -> bool:
    dim_ds = model.dimensions[dim_ref]["dataset"]
    return all(model.path(model.metric_dataset(a), dim_ds) is not None for a in model.atomic_metrics(metric_ref))


def _check_filters(plan, model, value_index, add) -> None:
    for i, f in enumerate(plan.filters):
        dim = model.dimensions[f.ref]
        n = len(f.values)
        if f.op in ("in", "not_in") and n < 1:
            add("plan.invalid_value", "in/not_in 至少需要一个值", "filters", i, "values")
        elif f.op in VALUE_OPS_ONE and n != 1:
            add("plan.invalid_value", f"{f.op} 需要一个值", "filters", i, "values")
        elif f.op == "between" and n != 2:
            add("plan.invalid_value", "between 需要两个值", "filters", i, "values")
        elif f.op in ("is_null", "not_null") and n:
            add("plan.invalid_value", f"{f.op} 不需要值", "filters", i, "values")
        if dim["type"] == "boolean" and any(not isinstance(v, bool) for v in f.values):
            add("plan.invalid_value", f"“{dim['label']}”只接受 true/false", "filters", i, "values")
        if dim["type"] == "numeric" and any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in f.values):
            add("plan.invalid_value", f"“{dim['label']}”只接受数值", "filters", i, "values")
        if (value_index is not None and dim["type"] in ("categorical", "geo") and dim.get("value_index")
                and f.op in ("=", "!=", "in", "not_in")):
            known = value_index.get(f.ref)
            if known is not None:
                for v in f.values:
                    if str(v) not in known:
                        add("plan.invalid_value", f"“{dim['label']}”中没有值“{v}”", "filters", i, "values")


def _all_refs(plan: QueryPlan) -> Iterable[tuple[tuple, str]]:
    for i, m in enumerate(plan.metrics):
        yield ("metrics", i), m.ref
    for i, d in enumerate(plan.dimensions):
        yield ("dimensions", i), d.ref
    for i, f in enumerate(plan.filters):
        yield ("filters", i), f.ref
    for i, o in enumerate(plan.order_by):
        yield ("order_by", i), o.ref
    for i, h in enumerate(plan.having):
        yield ("having", i), h.metric
    if plan.time and plan.time.dimension:
        yield ("time", "dimension"), plan.time.dimension
    if plan.detail:
        for i, f in enumerate(plan.detail.fields):
            yield ("detail", "fields", i), f
