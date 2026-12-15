"""上下文包 (03 §3 retrieve): 模型只在这个小而精确的对象集合里做选择。"""
from __future__ import annotations

import hashlib
import json

from askdata.planner.link import Linking
from askdata.semantic.model import SemanticModel

PROMPT_VERSION = "plan@2"

SYSTEM_PROMPT = """你是企业问数系统的“查询规划器”。你的唯一任务是把用户问题翻译成 QueryPlan JSON。

硬性规则:
1. 只能引用【上下文】中列出的指标 (metric.*) 与维度 (dim.*) ref, 绝不编造 ref、表名、列名或 SQL。
   retrieved_by_similarity 是按语义相似度召回的候选, 相似不等于口径相同: 说法明显不同 (如“净利润”与“净销售收入”) 时应 clarify 而不是直接使用。
2. 上下文里没有能回答问题的指标时, 输出 intent="reject", reject.reason="undefined_metric", 并在 suggestions 中给出上下文里最接近的指标名称。
3. 用户要求删除/修改/写入数据时, 输出 intent="reject", reject.reason="write_operation"。
4. 问题有多种合理口径且无法从上下文判断时, 输出 intent="clarify" 并给出 options (每个 option 带 patch)。
   但若用户明确授权你自行决定口径或维度 (如“你自己定”“让 AI 定”“你来决定”“按制度/办法评优”), 不要 clarify:
   结合 domain_instructions 与上下文指标直接给出 metric_query (可多选相关指标组合), 并在 assumptions 中写明所选维度、口径与权重。
5. 过滤值必须使用维度的“存储值”(上下文 values 中给出), 例如 batch_status 用 rejected 而不是“拒收”。
6. 时间: 【规则解析的时间】若给出, 必须原样使用; 否则按用户原话选择 relative / to_date / absolute; 未提及时间时用 {"type":"to_date","unit":"year"} 并写入 assumptions。
7. 你替用户做的任何默认 (排序、Top N、时间) 都写入 assumptions。
8. 只输出一个 JSON 对象, 不要输出解释。

QueryPlan 结构:
{"version":"1.0","intent":"metric_query|detail_query|clarify|reject","question":"...","release_id":<int>,
 "metrics":[{"ref":"metric.x"}],"dimensions":[{"ref":"dim.x"}],
 "time":{"dimension":null,"range":{"type":"relative","unit":"month","offset":-1,"count":1}|{"type":"to_date","unit":"year"}|{"type":"absolute","start":"YYYY-MM-DD","end":"YYYY-MM-DD"},"grain":null|"day|week|month|quarter|year"},
 "filters":[{"ref":"dim.x","op":"in","values":["存储值"]}],
 "compare":[{"type":"yoy|mom|pop|share"}],"having":[],"order_by":[{"ref":"metric.x|dim.x","dir":"desc|asc"}],"limit":100,
 "detail":null|{"entity":"ds.x","fields":["dim.x"],"max_rows":200},
 "clarify":null|{"reason":"ambiguous_term|missing_value|missing_metric|low_confidence","question":"...","options":[{"label":"...","patch":{...}}]},
 "reject":null|{"reason":"undefined_metric|write_operation|out_of_scope","message":"...","suggestions":[]},
 "assumptions":[{"field":"...","text":"...","source":"model"}],"evidence":[],"confidence":0.0-1.0}
relative: offset 是相对当前周期的起点偏移, 上个月 = offset -1 count 1; 近三个完整月 = offset -3 count 3。
"""


RETRIEVE_K = 6
RETRIEVE_MIN = 0.5


def build_context(model: SemanticModel, linking: Linking, draft: dict, time_rule: dict | None,
                  value_index: dict | None, as_of: str, vectors=None, question: str = "") -> tuple[str, str]:
    """返回 (上下文文本, context_hash)。

    指标 = 词典链接命中 + 澄清候选 + 向量召回 Top-K (补漏); 三者都为空时才给全目录。"""
    linked_metrics = [t.ref for l in linking.links for t in l.targets if t.kind == "metric"]
    linked_metrics += [o for l in linking.links for t in l.targets if t.kind == "ambiguous" for o in t.options]
    linked_metrics += [o["patch"]["metrics"][0]["ref"] for o in ((draft.get("clarify") or {}).get("options") or [])
                       if (o.get("patch") or {}).get("metrics")]
    retrieved = []
    if vectors is not None and question:
        retrieved = [{"ref": h.ref, "label": model.label(h.ref), "score": round(h.score, 3)}
                     for h in vectors.search(question, ["metric"], RETRIEVE_K) if h.score >= RETRIEVE_MIN]
    metrics = list(dict.fromkeys(linked_metrics + [r["ref"] for r in retrieved])) or list(model.metrics)
    metric_items = []
    dim_refs: list[str] = []
    for r in metrics:
        md = model.metrics[r]
        dims = [d for d in model.dimensions if model.dimension_allowed(r, d)]
        dim_refs += [d for d in dims if d not in dim_refs]
        metric_items.append({"ref": r, "label": md["label"], "type": md["type"],
                             "definition": md.get("definition_text", ""), "additivity": md.get("additivity", "additive")})
    dim_items = []
    for d in dim_refs:
        dd = model.dimensions[d]
        item = {"ref": d, "label": dd["label"], "type": dd["type"]}
        if dd.get("value_labels"):
            item["values"] = dd["value_labels"]
        elif value_index and d in value_index and len(value_index[d]) <= 12:
            item["values"] = value_index[d]
        dim_items.append(item)
    datasets = [{"ref": r, "label": ds["label"], "detail_fields": ds.get("detail_fields", [])}
                for r, ds in model.datasets.items() if ds.get("detail_fields")]
    ctx = {
        "today": as_of,
        "release_id": model.release_id,
        "domain_instructions": model.snapshot.get("release", {}).get("instructions") or [],
        "metrics": metric_items,
        "dimensions": dim_items,
        "detail_datasets": datasets,
        "retrieved_by_similarity": retrieved,
        "linked": [{"span": l.span, "targets": [t.ref or "|".join(t.options) for t in l.targets],
                    "values": [list(t.values) for t in l.targets if t.values]} for l in linking.links],
        "time_rule": time_rule,
        "rule_draft": {k: draft.get(k) for k in ("intent", "metrics", "dimensions", "filters", "compare", "order_by",
                                                 "limit", "detail")},
    }
    text = json.dumps(ctx, ensure_ascii=False)
    return text, hashlib.sha256(text.encode()).hexdigest()[:16]


def user_prompt(question: str, context_text: str, errors: list[dict] | None = None,
                previous: dict | None = None) -> str:
    parts = [f"【上下文】\n{context_text}", f"【问题】\n{question}"]
    if errors:
        parts.append("【上一次输出未通过校验, 请修正】\n" + json.dumps(previous, ensure_ascii=False)
                     + "\n错误: " + json.dumps(errors, ensure_ascii=False))
    parts.append("只输出 QueryPlan JSON。")
    return "\n\n".join(parts)
