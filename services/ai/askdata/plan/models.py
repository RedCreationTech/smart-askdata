"""QueryPlan 1.0 (docs/design/02-queryplan-protocol.md) 的 Pydantic 模型。

与 Core 侧 Malli schema 保持一致, 一致性由 contracts/queryplan/*.json 契约测试保证。
所有模型 extra="forbid": 未知字段一律拒绝 (校验规则 V1)。
"""
from __future__ import annotations

import datetime as dt
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

REF_PATTERN = r"^(metric|dim)\.[a-z][a-z0-9_]*$"
DS_PATTERN = r"^ds\.[a-z][a-z0-9_]*$"

Ref = Annotated[str, Field(pattern=REF_PATTERN)]
DatasetRef = Annotated[str, Field(pattern=DS_PATTERN)]
Unit = Literal["day", "week", "month", "quarter", "year"]
Grain = Unit


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RefItem(Closed):
    ref: Ref


class RelativeRange(Closed):
    type: Literal["relative"]
    unit: Unit
    offset: int
    count: Annotated[int, Field(ge=1)]


class ToDateRange(Closed):
    type: Literal["to_date"]
    unit: Unit


class AbsoluteRange(Closed):
    type: Literal["absolute"]
    start: dt.date
    end: dt.date


class AllRange(Closed):
    type: Literal["all"]


TimeRange = Annotated[
    Union[RelativeRange, ToDateRange, AbsoluteRange, AllRange], Field(discriminator="type")
]


class TimeSpec(Closed):
    dimension: Optional[Ref] = None
    range: TimeRange
    grain: Optional[Grain] = None


FilterOp = Literal["=", "!=", "in", "not_in", ">", ">=", "<", "<=", "between", "like", "is_null", "not_null"]


class Filter(Closed):
    ref: Ref
    op: FilterOp
    values: list[Any] = Field(default_factory=list)


class Compare(Closed):
    type: Literal["yoy", "mom", "pop", "share"]


class Having(Closed):
    metric: Ref
    op: Literal["=", "!=", ">", ">=", "<", "<="]
    value: float


class OrderBy(Closed):
    ref: Ref
    dir: Literal["asc", "desc"] = "desc"


class Detail(Closed):
    entity: DatasetRef
    fields: list[Ref]
    max_rows: Annotated[int, Field(ge=1, le=1000)] = 200


class ClarifyOption(Closed):
    label: str
    description: Optional[str] = None
    patch: dict[str, Any]


class Clarify(Closed):
    reason: Literal["ambiguous_term", "missing_value", "missing_metric", "low_confidence"]
    question: str
    options: list[ClarifyOption] = Field(default_factory=list)
    partial_plan: Optional[dict[str, Any]] = None


class Reject(Closed):
    reason: Literal["undefined_metric", "write_operation", "out_of_scope", "policy_denied"]
    message: str
    suggestions: list[str] = Field(default_factory=list)


class Assumption(Closed):
    field: str
    text: str
    source: Literal["default", "rule", "model"] = "default"


class Evidence(Closed):
    span: str
    target: str
    via: Literal["exact", "synonym", "value_index", "value_alias", "ambiguous", "time_rule", "vector", "model"]
    score: Annotated[float, Field(ge=0, le=1)] = 1.0


class QueryPlan(Closed):
    version: Literal["1.0"] = "1.0"
    intent: Literal["metric_query", "detail_query", "clarify", "reject"]
    question: str
    release_id: Annotated[int, Field(ge=1)]
    metrics: Annotated[list[RefItem], Field(max_length=5)] = Field(default_factory=list)
    dimensions: Annotated[list[RefItem], Field(max_length=4)] = Field(default_factory=list)
    time: Optional[TimeSpec] = None
    filters: list[Filter] = Field(default_factory=list)
    compare: list[Compare] = Field(default_factory=list)
    having: list[Having] = Field(default_factory=list)
    order_by: list[OrderBy] = Field(default_factory=list)
    limit: Annotated[int, Field(ge=1, le=50000)] = 100
    detail: Optional[Detail] = None
    clarify: Optional[Clarify] = None
    reject: Optional[Reject] = None
    assumptions: list[Assumption] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    confidence: Annotated[float, Field(ge=0, le=1)] = 1.0


class InjectedFilter(Filter):
    policy_id: Optional[int] = None


class ColumnMask(Closed):
    ref: Ref
    mode: Literal["mask"]


class Approval(Closed):
    run_id: str
    as_of: dt.date
    user_id: int
    release_id: int
    injected_filters: list[InjectedFilter] = Field(default_factory=list)
    column_masks: list[ColumnMask] = Field(default_factory=list)
    datasource_ids: list[int] = Field(default_factory=list)
    plan_hash: str
    signature: str


class ApprovedPlan(Closed):
    plan: QueryPlan
    approved: Approval
