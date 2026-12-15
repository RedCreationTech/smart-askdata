"""链接节点 (03 §3 link): 把问题中的片段链接到语义对象。确定性, 不用 LLM。

词典来源: 指标/维度/数据集名称, 同义词 (Term), 维度值索引 (含 value_labels 展示值)。
匹配: 规范化后自左向右最长匹配; 一个片段可对应多个候选 (如“产品”→ 销售产品 / 生产产品), 由规划阶段按可达性消歧。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Optional

from askdata.semantic.model import SemanticModel


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text)
    return re.sub(r"\s+", "", t).lower()


@dataclass(frozen=True)
class Target:
    kind: str                 # metric | dimension | dataset | value | ambiguous
    ref: str                  # metric/dim/ds ref; value 时为维度 ref
    values: tuple = ()        # value 时的存储值
    options: tuple = ()       # ambiguous 时的候选指标
    via: str = "exact"


@dataclass
class Link:
    span: str
    start: int
    end: int
    targets: list[Target]


@dataclass
class Linking:
    links: list[Link] = field(default_factory=list)

    def of_kind(self, kind: str) -> list[Link]:
        return [l for l in self.links if any(t.kind == kind for t in l.targets)]


class Linker:
    def __init__(self, model: SemanticModel, value_index: Optional[dict[str, list[str]]] = None):
        self.model = model
        self.lexicon: dict[str, list[Target]] = {}
        add = self._add
        for ref, m in model.metrics.items():
            add(m["label"], Target("metric", ref))
        for ref, d in model.dimensions.items():
            add(d["label"], Target("dimension", ref))
            base = re.sub(r"[\(（].*?[\)）]", "", d["label"])       # “产品(生产)” 也以“产品”出现
            if base != d["label"]:
                add(base, Target("dimension", ref, via="synonym"))
            for raw, label in (d.get("value_labels") or {}).items():
                if raw in ("true", "false"):
                    continue
                add(label, Target("value", ref, (raw,), via="value_index"))
        for ref, ds in model.datasets.items():
            add(ds["label"], Target("dataset", ref))
        for t in model.terms:
            tg = t["target"]
            if t["kind"] == "ambiguous":
                add(t["text"], Target("ambiguous", "", options=tuple(tg), via="ambiguous"))
            elif t["kind"] == "value_alias":
                add(t["text"], Target("value", tg["dim"], tuple(tg.get("values") or [tg.get("value")]), via="value_alias"))
            elif isinstance(tg, str):
                kind = {"metric": "metric", "dim": "dimension", "ds": "dataset"}[tg.split(".")[0]]
                add(t["text"], Target(kind, tg, via="synonym"))
        for dim_ref, values in (value_index or {}).items():
            for v in values:
                if v is not None and str(v).strip():
                    add(str(v), Target("value", dim_ref, (v,), via="value_index"))
        self._max = max((len(k) for k in self.lexicon), default=1)

    def _add(self, text: str, target: Target) -> None:
        key = normalize(text)
        if not key:
            return
        lst = self.lexicon.setdefault(key, [])
        if target not in lst:
            lst.append(target)

    def link(self, question: str) -> Linking:
        q = normalize(question)
        out = Linking()
        i = 0
        while i < len(q):
            for n in range(min(self._max, len(q) - i), 0, -1):
                piece = q[i:i + n]
                if piece in self.lexicon:
                    targets = self._prefer_value_alias(self.lexicon[piece])
                    out.links.append(Link(piece, i, i + n, targets))
                    i += n
                    break
            else:
                i += 1
        return out

    @staticmethod
    def _prefer_value_alias(targets: list[Target]) -> list[Target]:
        # 同一片段既是维度名又是维度值时 (如“医院”), 保留全部, 由规划阶段根据上下文取舍
        return list(targets)


def build_value_index(model: SemanticModel, conns, max_values: int = 5000) -> dict[str, list[str]]:
    """对 value_index=true 的维度执行 SELECT DISTINCT, 返回 {dim_ref: [存储值]}。"""
    import sqlglot
    from sqlglot import exp

    out: dict[str, list[str]] = {}
    for ref, d in model.dimensions.items():
        if not d.get("value_index"):
            continue
        ds = model.datasets[d["dataset"]]
        src = ds["source"]
        dialect = model.dialect_of(ds["datasource"])
        col = sqlglot.parse_one(d["expr"])
        table = exp.table_(src["table"], db=src.get("schema") if dialect == "postgres" else None)
        sql = exp.select(exp.alias_(col, "v")).distinct().from_(table).where(
            exp.Not(this=exp.Is(this=col.copy(), expression=exp.Null()))).limit(max_values + 1).sql(dialect, identify=True)
        conn = conns.connect(ds["datasource"], 30000)
        try:
            with conn.cursor() as cur:
                cur.execute(sql.replace("%", "%%"))
                vals = [r[0] for r in cur.fetchall()]
        finally:
            conn.close()
        if len(vals) <= max_values:
            out[ref] = [str(v) for v in vals]
    return out
