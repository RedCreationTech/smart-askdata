"""逻辑建表 IR (方言无关) + 校验 + 从数据样本推断。

LLM 只负责产出这一层的 JSON (理解意图), 由 askdata.ddl.compile 确定性翻译成各库 DDL (程序负责执行)。
这样模型不需要"记住"五种方言, 生成不可靠的问题被隔离在结构层。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

LOGICAL_TYPES = ("integer", "bigint", "smallint", "decimal", "varchar", "text",
                 "boolean", "date", "timestamp", "json", "blob", "uuid")

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
SAFE_DEFAULT_RE = re.compile(r"^[A-Za-z0-9_\.'\-+ :()]+$")


class DdlError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class Column:
    name: str
    type: str
    length: Optional[int] = None
    precision: Optional[int] = None
    scale: Optional[int] = None
    nullable: bool = True
    pk: bool = False
    unique: bool = False
    autoincrement: bool = False
    default: Optional[str] = None
    comment: Optional[str] = None


@dataclass
class Index:
    columns: list[str]
    name: Optional[str] = None
    unique: bool = False


@dataclass
class GraphRelationship:
    type: str
    from_label: str
    to_label: str
    properties: list[str] = field(default_factory=list)


@dataclass
class DdlSpec:
    table: str
    schema: Optional[str] = None
    comment: Optional[str] = None
    columns: list[Column] = field(default_factory=list)
    indexes: list[Index] = field(default_factory=list)
    relationships: list[GraphRelationship] = field(default_factory=list)

    @property
    def pk(self) -> list[str]:
        return [c.name for c in self.columns if c.pk]


def _check_name(kind: str, v: Any) -> str:
    if not isinstance(v, str) or not NAME_RE.match(v):
        raise DdlError("ddl.invalid_ir", f"{kind} 名不合法: {v!r} (字母/下划线开头, 最长 63, 仅字母数字下划线)")
    return v


def _int_opt(v: Any, field_name: str, lo: int, hi: int) -> Optional[int]:
    if v is None:
        return None
    if not isinstance(v, int) or not lo <= v <= hi:
        raise DdlError("ddl.invalid_ir", f"{field_name} 必须是 {lo}-{hi} 的整数, 收到 {v!r}")
    return v


def parse(obj: dict) -> DdlSpec:
    """严格校验 LLM/用户给出的 IR; 不合法立刻报错 (供 author 的自动修正循环使用)。"""
    if not isinstance(obj, dict):
        raise DdlError("ddl.invalid_ir", "IR 必须是 JSON 对象")
    table = _check_name("表", obj.get("table"))
    schema = obj.get("schema")
    if schema is not None:
        _check_name("schema", schema)
    comment = obj.get("comment")
    if comment is not None and (not isinstance(comment, str) or len(comment) > 500):
        raise DdlError("ddl.invalid_ir", "表注释必须是不超过 500 字的字符串")
    cols_in = obj.get("columns")
    if not isinstance(cols_in, list) or not cols_in:
        raise DdlError("ddl.invalid_ir", "columns 必须是非空数组")
    if len(cols_in) > 200:
        raise DdlError("ddl.invalid_ir", "单表最多 200 列")
    cols: list[Column] = []
    seen = set()
    for raw in cols_in:
        if not isinstance(raw, dict):
            raise DdlError("ddl.invalid_ir", "columns 的每一项必须是对象")
        name = _check_name("列", raw.get("name"))
        if name.lower() in seen:
            raise DdlError("ddl.invalid_ir", f"列名重复: {name}")
        seen.add(name.lower())
        t = str(raw.get("type", "")).lower()
        if t not in LOGICAL_TYPES:
            raise DdlError("ddl.invalid_ir", f"列 {name} 的类型 {raw.get('type')!r} 不在允许集合: {', '.join(LOGICAL_TYPES)}")
        length = _int_opt(raw.get("length"), f"列 {name} 的 length", 1, 65535)
        precision = _int_opt(raw.get("precision"), f"列 {name} 的 precision", 1, 65)
        scale = _int_opt(raw.get("scale"), f"列 {name} 的 scale", 0, 30)
        if t == "varchar" and length is None:
            raise DdlError("ddl.invalid_ir", f"列 {name} 是 varchar, 必须给 length")
        if t == "decimal" and precision is None:
            raise DdlError("ddl.invalid_ir", f"列 {name} 是 decimal, 必须给 precision")
        if scale is not None and precision is not None and scale > precision:
            raise DdlError("ddl.invalid_ir", f"列 {name} 的 scale 不能大于 precision")
        default = raw.get("default")
        if default is not None:
            if not isinstance(default, str) or not SAFE_DEFAULT_RE.match(default):
                raise DdlError("ddl.invalid_ir", f"列 {name} 的默认值不合法: {default!r}")
        comment_c = raw.get("comment")
        if comment_c is not None and (not isinstance(comment_c, str) or len(comment_c) > 500):
            raise DdlError("ddl.invalid_ir", f"列 {name} 的注释不合法")
        cols.append(Column(name=name, type=t, length=length, precision=precision, scale=scale,
                           nullable=bool(raw.get("nullable", True)), pk=bool(raw.get("pk", False)),
                           unique=bool(raw.get("unique", False)),
                           autoincrement=bool(raw.get("autoincrement", False)),
                           default=default, comment=comment_c))
    names = {c.name for c in cols}
    idxs: list[Index] = []
    for raw in obj.get("indexes") or []:
        if not isinstance(raw, dict) or not isinstance(raw.get("columns"), list) or not raw["columns"]:
            raise DdlError("ddl.invalid_ir", "indexes 的每一项必须含非空 columns 数组")
        missing = [c for c in raw["columns"] if c not in names]
        if missing:
            raise DdlError("ddl.invalid_ir", f"索引引用了不存在的列: {', '.join(missing)}")
        iname = raw.get("name")
        if iname is not None:
            _check_name("索引", iname)
        idxs.append(Index(columns=list(raw["columns"]), name=iname, unique=bool(raw.get("unique", False))))
    graph_relationships: list[GraphRelationship] = []
    for raw in obj.get("relationships") or []:
        if not isinstance(raw, dict):
            raise DdlError("ddl.invalid_ir", "relationships 的每一项必须是对象")
        rel_type = _check_name("关系类型", raw.get("type"))
        from_label = _check_name("关系起点标签", raw.get("from_label") or table)
        to_label = _check_name("关系终点标签", raw.get("to_label"))
        props = raw.get("properties") or []
        if not isinstance(props, list) or len(props) > 50:
            raise DdlError("ddl.invalid_ir", "关系 properties 必须是不超过 50 项的数组")
        graph_relationships.append(GraphRelationship(
            type=rel_type, from_label=from_label, to_label=to_label,
            properties=[_check_name("关系属性", p) for p in props]))
    pk_cols = [c for c in cols if c.pk]
    if len(pk_cols) > 1:
        for c in pk_cols:
            c.nullable = False
    for c in cols:
        if c.pk:
            c.nullable = False
        if c.autoincrement and not c.pk:
            raise DdlError("ddl.invalid_ir", f"自增列 {c.name} 必须是主键")
    return DdlSpec(table=table, schema=schema, comment=comment, columns=cols, indexes=idxs,
                   relationships=graph_relationships)


def to_dict(spec: DdlSpec) -> dict:
    return {"table": spec.table, "schema": spec.schema, "comment": spec.comment,
            "columns": [{k: v for k, v in c.__dict__.items() if v is not None}
                        for c in spec.columns],
            "indexes": [{"columns": i.columns, "name": i.name, "unique": i.unique} for i in spec.indexes],
            "relationships": [r.__dict__ for r in spec.relationships]}


# ============================================================================ 从数据样本推断 (不依赖模型)
_SAMPLE_HEADER_EXACT_COMMENTS = {
    "id": "主键ID",
    "batch_no": "批次号",
    "product_name": "产品名称",
    "made_at": "生产日期",
    "yield_rate": "收率",
    "qty": "数量",
    "quantity": "数量",
    "created_at": "创建时间",
    "updated_at": "更新时间",
}

_SAMPLE_HEADER_TOKEN_COMMENTS = {
    "student": "学生",
    "batch": "批次",
    "product": "产品",
    "name": "名称",
    "no": "号",
    "code": "编码",
    "id": "ID",
    "date": "日期",
    "time": "时间",
    "at": "时间",
    "rate": "率",
    "yield": "收率",
    "qty": "数量",
    "quantity": "数量",
    "created": "创建",
    "updated": "更新",
}


def _header_comment(name: str) -> Optional[str]:
    """从常见英文业务字段名生成保守的中文注释；不能完整识别时不臆造。"""
    normalized = name.lower()
    if normalized in _SAMPLE_HEADER_EXACT_COMMENTS:
        return _SAMPLE_HEADER_EXACT_COMMENTS[normalized]
    parts = normalized.split("_")
    if parts and all(part in _SAMPLE_HEADER_TOKEN_COMMENTS for part in parts):
        return "".join(_SAMPLE_HEADER_TOKEN_COMMENTS[part] for part in parts)
    return None


def sample_header(raw: Any, position: int) -> tuple[str, Optional[str]]:
    """解析样本表头，支持 ``field（注释）``、``field:注释`` 与中文表头。"""
    original = str(raw).strip()
    base, explicit_comment = original, None

    bracketed = re.fullmatch(r"\s*(.+?)\s*[（(]\s*([^()（）]+?)\s*[)）]\s*", original)
    if bracketed:
        base, explicit_comment = bracketed.group(1), bracketed.group(2)
    else:
        separated = re.fullmatch(r"\s*([^:：|]+?)\s*[:：|]\s*(.+?)\s*", original)
        if separated:
            base, explicit_comment = separated.group(1), separated.group(2)

    safe = re.sub(r"[^A-Za-z0-9_]", "_", base).strip("_") or f"col_{position}"
    if not NAME_RE.match(safe):
        safe = f"col_{position}"

    # 中文表头不能直接作为跨库列名时，保留为业务注释，避免语义丢失。
    contains_cjk = bool(re.search(r"[\u3400-\u9fff]", original))
    comment = explicit_comment or (original if safe.startswith("col_") and contains_cjk else None)
    return safe, comment or _header_comment(safe)


def _infer_type(values: list) -> tuple[str, Optional[int], Optional[int], Optional[int]]:
    import datetime as dt
    from decimal import Decimal, InvalidOperation

    vals = [v for v in values if v is not None and v != ""]
    if not vals:
        return "text", None, None, None

    def all_of(t):
        return all(isinstance(v, t) and not isinstance(v, bool) for v in vals)

    if all(isinstance(v, bool) for v in vals):
        return "boolean", None, None, None
    def numeric_type(numbers, *, minimum_precision=0, minimum_scale=0):
        try:
            decimals = [Decimal(str(n)) for n in numbers]
            if not all(n.is_finite() for n in decimals):
                raise InvalidOperation
            scale = max(minimum_scale, *(max(0, -n.as_tuple().exponent) for n in decimals))
            digits = max(max(1, len(n.as_tuple().digits) + n.as_tuple().exponent) for n in decimals)
            precision = max(minimum_precision, digits + scale + 2)
            if precision > 38 or scale > 30:
                raise DdlError("ddl.sample_numeric_overflow", "样本数值的精度或小数位超出跨数据库支持范围，请调整字段类型")
            return "decimal", None, precision, scale
        except InvalidOperation as exc:
            raise DdlError("ddl.invalid_sample", "样本包含非有限数值") from exc

    if all_of(int):
        if any(v < -(2**63) or v > 2**63 - 1 for v in vals):
            return numeric_type(vals)
        return ("bigint" if any(v < -(2**31) or v > 2**31 - 1 for v in vals) else "integer"), None, None, None
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
        return numeric_type(vals, minimum_precision=18, minimum_scale=4)
    # 粘贴的 CSV 样本全是字符串, 按字面量再判一次, 否则数值列会被推成 varchar
    if all(isinstance(v, str) for v in vals):
        text = [v.strip() for v in vals]
        # 编码如 00123 的前导零有业务意义，不能当整数转换。
        leading_zero = any(re.match(r"^[+-]?0\d", t) for t in text)
        if not leading_zero and all(re.fullmatch(r"[+-]?\d+", t) for t in text):
            ints = [int(t) for t in text]
            if any(v < -(2**63) or v > 2**63 - 1 for v in ints):
                return numeric_type(text)
            return ("bigint" if any(v < -(2**31) or v > 2**31 - 1 for v in ints) else "integer"), None, None, None
        if not leading_zero and all(re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", t)
                                    for t in text):
            return numeric_type(text)
    try:
        parsed = [dt.date.fromisoformat(v) if isinstance(v, str) and "-" in v else v for v in vals]
        if all(isinstance(v, dt.date) and not isinstance(v, dt.datetime) for v in parsed):
            return "date", None, None, None
    except (ValueError, TypeError):
        pass
    try:
        if all(isinstance(v, str) and ("T" in v or " " in v) for v in vals):
            parsed_times = [dt.datetime.fromisoformat(v) for v in vals]
            if all(v.tzinfo is None for v in parsed_times):
                return "timestamp", None, None, None
    except (ValueError, TypeError):
        pass
    maxlen = max((len(str(v)) for v in vals), default=0)
    if maxlen > 255:
        return "text", None, None, None
    return "varchar", max(1, min(255, max(maxlen * 2, 16))), None, None


def from_sample(columns: list[str], rows: list[list], table: str, schema: Optional[str] = None,
                pk: Optional[str] = None) -> DdlSpec:
    """按样本列值与列名推断 IR，并从表头保留或生成字段注释。

    表头可写成 ``field_name（中文注释）``、``field_name:中文注释``；纯中文表头会
    转为安全列名并将原表头保存在注释中。常见英文业务字段会生成保守的中文注释。
    列名 *_id 且值全为整数的列默认为主键候选 (首个)。
    """
    if not columns:
        raise DdlError("ddl.invalid_sample", "样本没有列")
    cols = []
    for i, name in enumerate(columns):
        t, ln, p, s = _infer_type([r[i] if i < len(r) else None for r in rows])
        safe, comment = sample_header(name, i + 1)
        cols.append({"name": safe, "type": t, "nullable": any(i >= len(r) or r[i] is None or (r[i] == "" and t not in ("text", "varchar")) for r in rows),
                     **({"length": ln} if ln else {}), **({"precision": p, "scale": s} if p else {}),
                     **({"comment": comment} if comment else {})})
    pk_name = None
    if pk and any(c["name"] == pk for c in cols):
        pk_name = pk
    else:
        for i, c in enumerate(cols):
            values = [r[i] if i < len(r) else None for r in rows]
            if (c["name"].lower().endswith("_id") and c["type"] in ("integer", "bigint")
                    and values and all(v is not None and v != "" for v in values)
                    and len({int(v) for v in values}) == len(values)):
                pk_name = c["name"]
                break
    for c in cols:
        c["pk"] = c["name"] == pk_name
    return parse({"table": re.sub(r"[^A-Za-z0-9_]", "_", table).strip("_") or "t_sample",
                  "schema": schema, "columns": cols})
