"""链接诊断 (06 §3.4 “测试链接”): 一句话 → 词典命中、时间解析、没命中的片段与向量近邻、规则草稿。

给建模师检查 “这句话系统怎么理解”, 不调用大模型、不执行 SQL。可以用工作区快照 (含未发布的同义词) 构建词典,
值索引与向量索引沿用生效版本 (向量只用来给没命中的片段找近邻)。
"""
from __future__ import annotations

import datetime as dt
from typing import Optional

from askdata.planner import timeparse
from askdata.planner.link import Linker, Target, normalize
from askdata.planner.rules import RulePlanner
from askdata.semantic.model import SemanticModel

VIA = {"exact": "名称", "synonym": "同义词", "value_index": "维度值", "value_alias": "值别名", "ambiguous": "歧义词"}


def _target(model: SemanticModel, t: Target) -> dict:
    out = {"kind": t.kind, "ref": t.ref, "via": t.via, "via_label": VIA.get(t.via, t.via),
           "label": model.label(t.ref) if t.ref else ""}
    if t.kind == "value":
        labels = model.dimensions.get(t.ref, {}).get("value_labels") or {}
        out["values"] = [str(v) for v in t.values]
        out["value_labels"] = [labels.get(str(v), str(v)) for v in t.values]
    if t.kind == "ambiguous":
        out["options"] = [{"ref": r, "label": model.label(r)} for r in t.options]
    return out


def _draft_view(model: SemanticModel, d: dict) -> dict:
    out = {"intent": d["intent"], "confidence": d.get("confidence"),
           "metrics": [{"ref": m["ref"], "label": model.label(m["ref"])} for m in d.get("metrics", [])],
           "dimensions": [{"ref": x["ref"], "label": model.label(x["ref"])} for x in d.get("dimensions", [])],
           "filters": [{"ref": f["ref"], "label": model.label(f["ref"]), "op": f["op"], "values": f.get("values", [])}
                       for f in d.get("filters", [])],
           "assumptions": [a["text"] for a in d.get("assumptions", [])]}
    if d.get("clarify"):
        c = d["clarify"]
        out["clarify"] = {"reason": c["reason"], "question": c["question"], "options": [o["label"] for o in c["options"]]}
    if d.get("reject"):
        out["reject"] = {"reason": d["reject"]["reason"], "message": d["reject"]["message"],
                         "suggestions": d["reject"].get("suggestions", [])}
    return out


def link_report(model: SemanticModel, linker: Linker, rules: RulePlanner, vectors, question: str,
                as_of: dt.date) -> dict:
    norm = normalize(question)
    linking = linker.link(question)
    tp = timeparse.parse(norm, as_of)
    residual = []
    for seg in rules.residual_segments(question, linking):
        cands = []
        if vectors is not None:
            for h in vectors.search(seg, ["metric", "dimension", "value"], 6):
                c = {"kind": h.kind, "ref": h.ref, "label": model.label(h.ref), "text": h.text,
                     "score": round(float(h.score), 3), "source": h.source}
                if h.kind == "value":
                    c["values"] = [str(v) for v in h.values]
                cands.append(c)
        residual.append({"text": seg, "candidates": cands})
    draft = rules.plan(question, as_of, model.release_id, [])
    draft.pop("_normalized_question", None)
    return {"normalized": norm,
            "links": [{"span": l.span, "start": l.start, "end": l.end, "targets": [_target(model, t) for t in l.targets]}
                      for l in linking.links],
            "time": {"spans": tp.spans, "range": tp.range, "grain": tp.grain, "assumptions": tp.assumptions},
            "residual": residual,
            "vectors": vectors is not None,
            "draft": _draft_view(model, draft)}


def for_snapshot(base, snapshot: Optional[dict]):
    """base: 生效版本的 Planner。有工作区快照时用它重建词典与规则, 值索引与向量沿用 base。"""
    if not snapshot:
        return base.model, base.linker, base.rules
    model = SemanticModel(snapshot, 0)
    linker = Linker(model, base.value_index)
    return model, linker, RulePlanner(model, linker, base.vectors)
