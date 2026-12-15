"""规划图 (03 §3), 基于 LangGraph。

    draft ──┬─(写操作/歧义词: 确定性结论)──────────────────────────────> END
            ├─(无模型 / 规则草稿足够可信)──> validate ─┬─ ok ─────────────> END
            └─────────────────────────────> llm ─> validate ─┼─ ok ─> ground ─> END
                                                             ├─ 失败且可重试 ─> llm (≤2 次重试)
                                                             └─ 仍失败 ────> clarify(low_confidence) ─> END

ground (不静默替换, 03 §4): 模型选的指标必须有依据 — 规则草稿里的、词典命中的或对话历史里的。
词典里没有的说法 (营业额、订单量、赚了多少钱) 模型不能直接替用户选定口径: 模型的理解作为 “推荐” 选项
放在澄清的第一位, 其余是向量候选, 选了就执行。模型给出的维度值若字面包含用户的说法
(感冒灵 → 康宁感冒灵颗粒) 可直接使用, 并写入 assumptions。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
from typing import Any, Optional, TypedDict

from langgraph.graph import END, StateGraph

from askdata.plan.validate import PlanInvalid, parse_plan, validate
from askdata.planner import context as ctxmod
from askdata.planner.llm import LLMClient, LLMError, timed_call
from askdata.planner.link import Linker
from askdata.planner.rules import RulePlanner
from askdata.planner import timeparse
from askdata.semantic.model import SemanticModel

MAX_LLM_ATTEMPTS = 3
DELEGATED = re.compile(r"你自己|让\s*AI|由\s*AI|你来定|自行决定|自定.{0,4}维度", re.I)
DEFAULT_KEYS = {"version": "1.0", "metrics": [], "dimensions": [], "time": None, "filters": [], "compare": [],
                "having": [], "order_by": [], "limit": 100, "detail": None, "clarify": None, "reject": None,
                "assumptions": [], "evidence": [], "confidence": 0.7}


class PlanState(TypedDict, total=False):
    question: str
    history: list[dict]
    as_of: dt.date
    normalized: str
    draft: dict
    linking: Any
    time_rule: Optional[dict]
    plan: dict
    source: str
    errors: list[dict]
    attempts: int
    llm_calls: list[dict]
    timings: dict


class Planner:
    def __init__(self, model: SemanticModel, value_index: Optional[dict[str, list[str]]] = None,
                 llm: Optional[LLMClient] = None, mode: Optional[str] = None, confidence_threshold: float = 0.8,
                 vectors=None):
        self.model = model
        self.value_index = value_index or {}
        self.value_sets = {k: set(map(str, v)) for k, v in self.value_index.items()}
        self.linker = Linker(model, self.value_index)
        self.vectors = vectors
        self.rules = RulePlanner(model, self.linker, vectors)
        self.llm = llm
        self.mode = mode or os.environ.get("ASKDATA_PLANNER_MODE", "hybrid" if llm else "rule")
        self.threshold = confidence_threshold
        self.graph = self._build()

    # ------------------------------------------------------------------ graph
    def _build(self):
        g = StateGraph(PlanState)
        g.add_node("draft", self._draft)
        g.add_node("llm", self._llm)
        g.add_node("validate", self._validate)
        g.add_node("fallback", self._fallback)
        g.add_node("ground", self._ground)
        g.set_entry_point("draft")
        g.add_conditional_edges("draft", self._after_draft, {"end": END, "validate": "validate", "llm": "llm"})
        g.add_edge("llm", "validate")
        g.add_conditional_edges("validate", self._after_validate,
                                {"end": END, "ground": "ground", "llm": "llm", "fallback": "fallback"})
        g.add_edge("fallback", END)
        g.add_edge("ground", END)
        return g.compile()

    def run(self, question: str, as_of: dt.date, history: Optional[list[dict]] = None) -> dict:
        t0 = time.monotonic()
        state = self.graph.invoke({"question": question, "history": history or [], "as_of": as_of,
                                   "attempts": 0, "llm_calls": [], "timings": {}})
        state["timings"]["plan_ms"] = int((time.monotonic() - t0) * 1000)
        return {"normalized_question": state.get("normalized", question), "plan": state["plan"],
                "source": state.get("source"), "attempts": state.get("attempts", 0),
                "llm_calls": state.get("llm_calls", []), "timings": state["timings"],
                "errors": state.get("errors", [])}

    # ------------------------------------------------------------------ nodes
    def _draft(self, s: PlanState) -> PlanState:
        t0 = time.monotonic()
        draft = self.rules.plan(s["question"], s["as_of"], self.model.release_id, s.get("history"))
        normalized = draft.pop("_normalized_question", s["question"])
        tp = timeparse.parse(normalized, s["as_of"])
        s["timings"]["draft_ms"] = int((time.monotonic() - t0) * 1000)
        return {"draft": draft, "plan": draft, "source": "rule", "normalized": normalized,
                "linking": self.linker.link(normalized),
                "time_rule": {"range": tp.range, "grain": tp.grain} if tp.range else None}

    def _after_draft(self, s: PlanState) -> str:
        d = s["draft"]
        if d["intent"] == "reject" and d["reject"]["reason"] == "write_operation":
            return "end"
        if d["intent"] == "clarify" and d["clarify"]["reason"] == "ambiguous_term":
            return "end"
        if self.llm is None or self.mode == "rule":
            return "validate"
        if self.mode == "llm":
            return "llm"
        # hybrid: 规则草稿可信且可执行时直接用, 否则交给模型
        if d["intent"] in ("metric_query", "detail_query") and d.get("confidence", 0) >= self.threshold:
            return "validate"
        return "llm"

    def _llm(self, s: PlanState) -> PlanState:
        attempts = s.get("attempts", 0) + 1
        ctx_text, ctx_hash = ctxmod.build_context(self.model, s["linking"], s["draft"], s.get("time_rule"),
                                                  self.value_index, s["as_of"].isoformat(),
                                                  vectors=self.vectors, question=s["normalized"])
        prev = s["plan"] if s.get("source") == "llm" else None
        prompt = ctxmod.user_prompt(s["normalized"], ctx_text, s.get("errors") if prev else None, prev)
        try:
            obj, call = timed_call(self.llm, "plan", ctxmod.PROMPT_VERSION, ctx_hash, ctxmod.SYSTEM_PROMPT, prompt)
        except LLMError as e:
            return {"attempts": attempts, "errors": [{"code": "llm.error", "message": str(e), "path": []}],
                    "source": "llm_failed", "plan": s["draft"]}
        plan = self._postprocess(obj, s)
        return {"plan": plan, "source": "llm", "attempts": attempts,
                "llm_calls": s.get("llm_calls", []) + [call.to_dict()]}

    def _validate(self, s: PlanState) -> PlanState:
        if s.get("source") == "llm_failed":
            return {"errors": s.get("errors", [])}
        plan = s["plan"]
        try:
            errs = [e.to_dict() for e in validate(parse_plan(plan), self.model, self.value_sets)]
        except PlanInvalid as e:
            errs = [x.to_dict() for x in e.errors]
        return {"errors": errs}

    def _after_validate(self, s: PlanState) -> str:
        if not s.get("errors"):
            return "ground" if s.get("source") == "llm" else "end"
        if self.llm is not None and self.mode != "rule" and s.get("attempts", 0) < MAX_LLM_ATTEMPTS \
                and s.get("source") != "llm_failed":
            return "llm"
        return "fallback"

    def _fallback(self, s: PlanState) -> PlanState:
        draft = s["draft"]
        msg = "；".join(e["message"] for e in s.get("errors", [])[:3])
        plan = {**DEFAULT_KEYS, "intent": "clarify", "question": s["question"], "release_id": self.model.release_id,
                "evidence": draft.get("evidence", []), "confidence": 0.3,
                "clarify": {"reason": "low_confidence",
                            "question": "我没能完全理解这个问题" + (f"（{msg}）" if msg else "") + "，可以换个说法或选择下面的指标吗?",
                            "options": [{"label": self.model.label(m["ref"]), "patch": {"metrics": [m]}}
                                        for m in draft.get("metrics", [])[:3]],
                            "partial_plan": {k: draft.get(k) for k in ("time", "filters", "dimensions")}}}
        return {"plan": plan, "source": s.get("source", "rule") + "+fallback"}

    def _ground(self, s: PlanState) -> PlanState:
        draft, plan = s["draft"], s["plan"]
        c = draft.get("clarify") or {}
        keys = ("metrics", "dimensions", "filters", "compare", "order_by", "limit")
        if DELEGATED.search(s["normalized"]) and plan["intent"] in ("metric_query", "detail_query") and plan.get("metrics"):
            instructions = " ".join(self.model.snapshot.get("release", {}).get("instructions") or [])
            delegated_refs = {r for r in re.findall(r"metric\.[A-Za-z0-9_]+", instructions) if r in self.model.metrics}
            if delegated_refs and {m["ref"] for m in plan["metrics"]} <= delegated_refs:
                return {"plan": plan, "source": "llm+ground"}
        if draft["intent"] == "clarify" and c.get("reason") == "missing_value" and plan["intent"] == "metric_query":
            if self._values_literal(plan, draft, s["normalized"]):
                return {"plan": plan}
            return {"plan": self._as_option(draft, plan, keys, label=self._values_label(plan, draft)), "source": "llm+ground"}
        if draft["intent"] == "clarify" and c.get("reason") in ("missing_metric", "low_confidence"):
            if plan["intent"] in ("metric_query", "detail_query") and plan.get("metrics"):
                label = "、".join(self.model.label(m["ref"]) for m in plan["metrics"])
                return {"plan": self._as_option(draft, plan, keys, label=label), "source": "llm+ground"}
            if plan["intent"] == "clarify":
                return {"plan": self._merge_clarify(draft, plan, keys), "source": "llm+ground"}
            return {}
        # 其余情况: 模型选的指标要有依据 (规则草稿 / 词典命中 / 对话历史), 否则请用户确认
        if plan["intent"] == "metric_query" and plan.get("metrics"):
            grounded = {m["ref"] for m in draft.get("metrics", [])}
            grounded |= {t.ref for l in s["linking"].links for t in l.targets if t.kind == "metric"}
            grounded |= {m["ref"] for h in s.get("history", []) for m in (h.get("plan") or {}).get("metrics", [])}
            if DELEGATED.search(s["normalized"]):
                instructions = " ".join(self.model.snapshot.get("release", {}).get("instructions") or [])
                grounded |= {r for r in re.findall(r"metric\.[A-Za-z0-9_]+", instructions) if r in self.model.metrics}
                if self.vectors is not None:
                    grounded |= {h.ref for h in self.vectors.search(s["normalized"], ["metric"], ctxmod.RETRIEVE_K)
                                 if h.score >= ctxmod.RETRIEVE_MIN}
            if not {m["ref"] for m in plan["metrics"]} <= grounded:
                return {"plan": self._confirm(plan, s, keys), "source": "llm+ground"}
        return {}

    def _confirm(self, plan: dict, s: PlanState, keys: tuple) -> dict:
        """规则没找到指标、模型给出了一个: 以单选项澄清请用户确认 (选项带模型的完整理解)。"""
        refs = [m["ref"] for m in plan["metrics"]]
        label = "、".join(self.model.label(r) for r in refs)
        texts = [a["text"] for a in plan.get("assumptions", []) if a.get("field") != "time"]
        desc = "推荐 · " + ("; ".join(texts) if texts else (self.model.metrics.get(refs[0], {}).get("definition_text") or ""))
        segs = self.rules.residual_segments(s["normalized"], s["linking"])
        question = (f"指标库里没有“{segs[0]}”这个说法, 按“{label}”来统计可以吗?" if segs
                    else f"要按“{label}”来统计吗?")
        partial = {k: plan.get(k) for k in ("dimensions", "time", "filters", "compare", "order_by", "limit")}
        partial["intent"] = "metric_query"
        partial["assumptions"] = [a for a in plan.get("assumptions", []) if a.get("field") == "time"]
        # 记下 “哪个说法 → 模型推荐的指标”: 用户选了这个选项时, Core 据此生成待审核的同义词建议
        evidence = s["draft"].get("evidence", []) + ([{"span": segs[0], "target": r, "via": "model", "score": 0.5}
                                                      for r in refs] if segs else [])
        return {**DEFAULT_KEYS, "intent": "clarify", "question": s["question"], "release_id": self.model.release_id,
                "evidence": evidence, "assumptions": partial["assumptions"], "confidence": 0.5,
                "clarify": {"reason": "missing_metric", "question": question,
                            "options": [{"label": label, "description": desc.rstrip(" ·"),
                                         "patch": {k: plan.get(k) for k in keys}}],
                            "partial_plan": partial}}

    def _as_option(self, draft: dict, plan: dict, keys: tuple, label: str) -> dict:
        """模型的完整理解 → 澄清的第一个 (推荐) 选项; 原有候选中与它同指标的去掉。"""
        refs = [m["ref"] for m in plan.get("metrics", [])]
        texts = [a["text"] for a in plan.get("assumptions", []) if a.get("field") != "time"]
        desc = "推荐 · " + ("; ".join(texts) if texts else
                             (self.model.metrics.get(refs[0], {}).get("definition_text") or "") if refs else "")
        first = {"label": label, "description": desc.rstrip(" ·"), "patch": {k: plan.get(k) for k in keys}}
        partial = draft["clarify"].get("partial_plan") or {}
        sig = lambda p: (tuple(m["ref"] for m in (p.get("metrics") or partial.get("metrics") or [])),  # noqa: E731
                         json.dumps(p.get("filters", partial.get("filters")), sort_keys=True, ensure_ascii=False))
        rest = [o for o in draft["clarify"]["options"] if sig(o["patch"]) != sig(plan)]
        out = {**draft, "clarify": {**draft["clarify"], "options": [first] + rest[:3]}}
        # 推荐的指标若不在向量证据里, 补一条 “模型” 证据 (说法沿用触发澄清的片段), 供同义词建议使用
        ev = draft.get("evidence", [])
        span = next((e["span"] for e in ev if e.get("via") == "vector"), None)
        if span:
            out["evidence"] = ev + [{"span": span, "target": r, "via": "model", "score": 0.5}
                                    for r in refs if not any(e.get("target") == r for e in ev)]
        return out

    def _merge_clarify(self, draft: dict, plan: dict, keys: tuple) -> dict:
        """模型也选择澄清: 沿用规则的原因与候选 (带完整 patch), 模型提到的指标排在前面, 标签统一用指标名。"""
        by_ref = {o["patch"]["metrics"][0]["ref"]: o for o in draft["clarify"]["options"] if o["patch"].get("metrics")}
        order = []
        for o in (plan.get("clarify") or {}).get("options", []):
            for m in (o.get("patch") or {}).get("metrics", []) or []:
                r = m.get("ref") if isinstance(m, dict) else None
                if r in self.model.metrics and r not in order:
                    order.append(r)
        order += [r for r in by_ref if r not in order]
        opts = []
        for r in order[:4]:
            if r in by_ref:
                opts.append(by_ref[r])
            else:
                patch = {k: draft["clarify"].get("partial_plan", {}).get(k, DEFAULT_KEYS.get(k)) for k in keys}
                patch["metrics"] = [{"ref": r}]
                opts.append({"label": self.model.label(r), "description": self.model.metrics[r].get("definition_text"),
                             "patch": patch})
        question = (plan.get("clarify") or {}).get("question") or draft["clarify"]["question"]
        return {**draft, "clarify": {**draft["clarify"], "question": question, "options": opts}}

    def _values_literal(self, plan: dict, draft: dict, question: str) -> bool:
        """模型新加的过滤值都字面包含 (或被包含于) 问句里的某个片段 → 可直接使用。"""
        old = {(f["ref"], tuple(f.get("values", []))) for f in draft.get("filters", [])}
        new = [f for f in plan.get("filters", []) if (f["ref"], tuple(f.get("values", []))) not in old]
        segs = self.rules.residual_segments(question, self.linker.link(question))
        if not new or not segs:
            return False
        for f in new:
            for v in map(str, f.get("values", [])):
                if not any(seg in v or v in seg for seg in segs):
                    return False
        if not any(a.get("field") == "filters" for a in plan.get("assumptions", [])):
            plan.setdefault("assumptions", []).append(
                {"field": "filters", "text": "按包含该说法的值理解: " + "、".join(
                    f"{self.model.label(f['ref'])} = {'、'.join(map(str, f.get('values', [])))}" for f in new), "source": "model"})
        return True

    def _values_label(self, plan: dict, draft: dict) -> str:
        old = {f["ref"] for f in draft.get("filters", [])}
        new = [f for f in plan.get("filters", []) if f["ref"] not in old]
        return "；".join(f"{self.model.label(f['ref'])}：{'、'.join(map(str, f.get('values', [])))}" for f in new) or "按模型理解"

    # ------------------------------------------------------------------ helpers
    def _postprocess(self, obj: dict, s: PlanState) -> dict:
        plan = {**DEFAULT_KEYS, **{k: v for k, v in obj.items() if k in DEFAULT_KEYS or k == "intent"}}
        plan["question"] = s["question"]
        plan["release_id"] = self.model.release_id
        plan.setdefault("intent", "metric_query")
        tr = s.get("time_rule")
        if tr and plan["intent"] in ("metric_query", "detail_query"):
            t = plan.get("time") or {"dimension": None, "grain": None}
            if t.get("range") != tr["range"]:
                plan.setdefault("assumptions", []).append(
                    {"field": "time", "text": "时间范围以规则解析为准", "source": "rule"})
            t = {"dimension": t.get("dimension"), "range": tr["range"], "grain": tr.get("grain") or t.get("grain")}
            plan["time"] = t
        for a in plan.get("assumptions", []):
            a.setdefault("source", "model")
        # 证据以确定性链接为准
        plan["evidence"] = s["draft"].get("evidence", [])
        return plan
