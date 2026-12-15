"""规则规划器: 仅用 链接 + 时间规则 + 关键词 生成 QueryPlan。

用途: (1) 没有配置大模型时的兜底规划; (2) 作为大模型规划的"草稿"与上下文; (3) 评测基线。
规则覆盖不了的问题返回 low_confidence 澄清, 而不是猜。
"""
from __future__ import annotations

import datetime as dt
import difflib
import os
import re
from typing import Optional

from askdata.planner import timeparse
from askdata.planner.link import Linker, Linking, Target, normalize
from askdata.semantic.model import SemanticModel

WRITE_INTENT = re.compile(r"删除|删掉|删了|清空|清除|修改|更新|改成.*?(数据|记录)|插入|写入|drop\s|delete\s|update\s|truncate|insert\s", re.I)
DETAIL_INTENT = re.compile(r"列出|列一下|明细|清单|列表|有哪些|是哪些|哪几")
FOLLOWUP = re.compile(r"^(那|那么|换成|改成|再看|只看|如果是|看看)|呢[?？]?$")
NUM = r"(\d+|[一二两三四五六七八九十]+)"
# 指标名前后允许出现的“虚词”; 其他汉字紧贴指标名时 (如“净收入”“收入增长率"), 说明用户说的可能是另一个指标
BEFORE_OK = set("的各每按个是了吗呢和与及在上下本今去前后近最月年季度周日天区类型总共计多少看查问请帮我们你")
AFTER_OK = re.compile(r"^(量|的|是|了|吗|呢|和|与|及|同比|环比|占比|比重|排名|排行|趋势|走势|变化|对比|最|多少|怎么|如何|情况|表现|数据|数量|数值|分布|按|分|各|在|有|为|前|后|top|top|[?？,，。!！、]|$)", re.I)
BREAKDOWN = re.compile(r"各|每个|每一|分别|分布|哪个|哪些|哪家|哪位|排名|排行|按.{1,6}(分|拆|看)")
# 向量召回阈值 (BAAI/bge-small-zh-v1.5 余弦相似度, 按 demo 指标与维度值校准, 见 docs/design/03 §4)。
# 校准: 真同义 (营业额 0.76, 出货量 0.77, 退款金额 0.93) 与无关说法 (人均产出 0.72, 市场份额 0.71, 员工人数 0.69) 之间取 0.74。
# 指标从不因向量相似而静默替换: 候选只用于澄清选项、拒答建议和大模型上下文。换模型时需重新校准 (环境变量可覆盖)。
METRIC_CANDIDATE = float(os.environ.get("ASKDATA_VECTOR_METRIC_MIN", 0.74))   # 低于它不作为澄清选项
METRIC_SUGGEST = 0.45                                                         # 拒答时 “你可以问” 的建议下限
VALUE_ACCEPT = float(os.environ.get("ASKDATA_VECTOR_VALUE_ACCEPT", 0.88))      # 维度值: 字面相近 + 高相似 → 直接过滤 (写入 assumptions)
VALUE_CANDIDATE = float(os.environ.get("ASKDATA_VECTOR_VALUE_MIN", 0.75))      # 维度值: 中等相似 → 列出候选让用户选
# 问句里的虚词/句式, 不参与向量检索
FILLER = re.compile(r"怎么样|怎样|如何|多少|哪个|哪些|哪家|哪位|情况|排名|排行|趋势|走势|分布|对比|最好|最高|最低|最多|最少|"
                    r"一下|看看|查询|查一下|统计|列出|明细|清单|同比|环比|占比|比重|是什么|有没有|多大|几个|表现|数据")
STRIP = set("的各每按个是了吗呢和与及在请帮我们你看查问下上本今去前后近最总共计")
TOP_DESC = re.compile(r"(?:最高|最多|最大|前|top|Top|TOP|排名前|排行前)\s*的?\s*" + NUM + r"\s*(?:个|名|家|位|条|项|款|种)?")
TOP_ASC = re.compile(r"(?:最低|最少|最小|倒数|后)\s*的?\s*" + NUM + r"\s*(?:个|名|家|位|条|项|款|种)?")


class RulePlanner:
    def __init__(self, model: SemanticModel, linker: Linker, vectors=None):
        self.m = model
        self.linker = linker
        self.vectors = vectors          # askdata.vector.index.MemoryIndex | PgVectorIndex | None

    # ------------------------------------------------------------------
    def plan(self, question: str, as_of: dt.date, release_id: int,
             history: Optional[list[dict]] = None) -> dict:
        q = question.strip()
        base = self._skeleton(q, release_id)

        if WRITE_INTENT.search(q):
            return {**base, "intent": "reject", "confidence": 1.0,
                    "reject": {"reason": "write_operation", "message": "问数系统只读, 不能修改或删除数据。", "suggestions": []}}

        linking = self.linker.link(q)
        tp = timeparse.parse(q, as_of)
        metrics = self._metrics(linking)
        ambiguous = [l for l in linking.links if any(t.kind == "ambiguous" for t in l.targets)]

        # 多轮追问: 没有指标、句式省略 → 基于上一轮计划修改。
        # 短句里若有明显像指标的说法 (向量候选够高), 就不是追问而是在问一个新指标 (如 “今年的营业额”)。
        if history and not metrics and not ambiguous and (FOLLOWUP.search(q) or len(q) <= 8) \
                and not (not FOLLOWUP.search(q) and self._looks_like_new_metric(q, linking)):
            prev = history[-1]
            return self._followup(q, prev, linking, tp, base)

        evidence = [self._ev(l) for l in linking.links]
        evidence += [{"span": s, "target": "time", "via": "time_rule", "score": 1.0} for s in tp.spans]
        assumptions = [{"field": "time", "text": a, "source": "rule"} for a in tp.assumptions]
        time = {"dimension": None, "range": tp.range, "grain": tp.grain} if tp.range else None

        if ambiguous and not metrics:
            t = next(t for t in ambiguous[0].targets if t.kind == "ambiguous")
            partial = {"intent": "metric_query", "time": time or self._default_time(assumptions),
                       "filters": self._filters(linking, [o for o in t.options]),
                       "dimensions": [{"ref": d} for d in self._dims(linking, list(t.options))]}
            return {**base, "intent": "clarify", "evidence": evidence, "assumptions": assumptions, "confidence": 0.5,
                    "clarify": {"reason": "ambiguous_term",
                                "question": f"“{ambiguous[0].span}”有多种口径, 想看哪一个?",
                                "options": [{"label": self.m.label(o),
                                             "description": self.m.metrics[o].get("definition_text"),
                                             "patch": {"metrics": [{"ref": o}]}} for o in t.options],
                                "partial_plan": partial}}

        datasets = [t.ref for l in linking.links for t in l.targets if t.kind == "dataset"]
        if DETAIL_INTENT.search(q) and datasets and not metrics:
            return self._detail(q, base, datasets[0], linking, time, evidence, assumptions)

        args = (q, as_of, release_id, linking, tp)
        if not metrics:
            # 词典没命中指标: 向量召回候选 → 澄清; 都不像 → 拒答并给出建议 (03 §4 missing metric)
            cands = self._metric_candidates(self.residual_segments(q, linking) + [q])
            top = cands[0] if cands else None
            if top and top[0].score >= METRIC_CANDIDATE:
                picked = [(h, text) for h, text in cands if h.score >= max(METRIC_CANDIDATE, top[0].score - 0.12)][:3]
                ev = evidence + [{"span": text if text != q else self.phrase(q, tp), "target": h.ref, "via": "vector",
                                  "score": _score(h)} for h, text in picked]
                word = top[1] if top[1] != q else self.phrase(q, tp)
                return self._clarify_metrics(base, args, [h.ref for h, _ in picked], word, ev, assumptions, time,
                                             reason="missing_metric")
            suggestions = [self.m.label(h.ref) for h, _ in cands if h.score >= METRIC_SUGGEST][:3] or self._suggest(q)
            return {**base, "intent": "reject", "evidence": evidence, "confidence": 0.7,
                    "reject": {"reason": "undefined_metric",
                               "message": "没有在指标库中找到问题对应的指标, 系统不会临时编造口径。",
                               "suggestions": suggestions}}

        suspicious = self._suspicious_metric_spans(q, linking)
        if suspicious and not history:
            span, word, ref = suspicious[0]
            # 候选: 向量召回的相近指标 (按相似度) + 词典命中的那个指标
            hits = [h for h, _ in self._metric_candidates([word]) if h.score >= METRIC_CANDIDATE][:3]
            refs = [h.ref for h in hits]
            if ref not in refs:
                refs = refs[:2] + [ref]
            ev = evidence + [{"span": word, "target": h.ref, "via": "vector", "score": _score(h)} for h in hits]
            return self._clarify_metrics(base, args, refs, word, ev, assumptions, time, reason="low_confidence")
        draft = self.plan_without_check(*args, metrics, evidence, assumptions, time)
        return self._fuzzy_values(draft, q, linking, metrics) if self.vectors else draft

    # ------------------------------------------------------------------ 向量召回
    def _covered(self, q: str, linking: Linking) -> set[int]:
        nq = normalize(q)
        covered = set()
        for l in linking.links:
            covered.update(range(l.start, l.end))
        for s in timeparse.parse(q, dt.date.today()).spans:
            i = nq.find(normalize(s))
            if i >= 0:
                covered.update(range(i, i + len(normalize(s))))
        return covered

    def residual_segments(self, q: str, linking: Linking) -> list[str]:
        """没被词典和时间规则覆盖的片段, 去掉虚词后至少 2 个汉字 (如 “哪个产品卖得最好” → [“卖得”])。"""
        nq = normalize(q)
        covered = self._covered(q, linking)
        runs, cur = [], ""
        for i, ch in enumerate(nq):
            if i in covered:
                if cur:
                    runs.append(cur)
                cur = ""
            else:
                cur += ch
        if cur:
            runs.append(cur)
        out = []
        for run in runs:
            for part in FILLER.split(run):
                part = re.sub(r"[^一-龥a-z0-9]", "", part)
                while part and part[0] in STRIP:
                    part = part[1:]
                while part and part[-1] in STRIP:
                    part = part[:-1]
                if len(re.findall(r"[一-龥]", part)) >= 2 and part not in out:
                    out.append(part)
        return out

    @staticmethod
    def phrase(q: str, tp) -> str:
        """整句触发的向量候选: 去掉时间说法、虚词句式和首尾虚字, 留下像 “订单量” 这样的说法 (用于证据与同义词建议)。"""
        t = normalize(q)
        for s in tp.spans:
            t = t.replace(normalize(s), " ")
        t = FILLER.sub(" ", t)
        parts = [re.sub(r"[^一-龥a-z0-9]", "", p) for p in t.split()]
        parts = [p.strip("".join(STRIP)) for p in parts]
        parts = [p for p in parts if len(re.findall(r"[一-龥]", p)) >= 2]
        return max(parts, key=len) if parts else q

    def _looks_like_new_metric(self, q: str, linking: Linking) -> bool:
        cands = self._metric_candidates(self.residual_segments(q, linking))
        return bool(cands) and cands[0][0].score >= METRIC_CANDIDATE

    def _metric_candidates(self, texts: list[str]) -> list[tuple]:
        """[(Hit, 触发它的文字)], 按相似度降序, 每个指标只留最高分。"""
        if not self.vectors:
            return []
        best: dict[str, tuple] = {}
        for text in texts:
            for h in self.vectors.search(text, ["metric"], 5):
                if h.ref in self.m.metrics and (h.ref not in best or h.score > best[h.ref][0].score):
                    best[h.ref] = (h, text)
        return sorted(best.values(), key=lambda x: -x[0].score)

    def _clarify_metrics(self, base, args, refs, word, evidence, assumptions, time, reason) -> dict:
        """指标澄清: 每个选项带完整的 patch (指标 + 该指标下可达的维度/过滤/排序), 选哪个都能直接执行。"""
        drafts = {r: self.plan_without_check(*args, [r], evidence, assumptions, time) for r in refs}
        first = drafts[refs[0]]
        keys = ("metrics", "dimensions", "filters", "compare", "order_by", "limit")
        question = (f"指标库里没有“{word}”, 你是想看“{self.m.label(refs[0])}”吗?" if len(refs) == 1
                    else f"指标库里没有“{word}”, 你想看的是下面哪一个?")
        return {**base, "intent": "clarify", "evidence": evidence, "assumptions": first["assumptions"], "confidence": 0.4,
                "clarify": {"reason": reason, "question": question,
                            "options": [{"label": self.m.label(r), "description": self.m.metrics[r].get("definition_text"),
                                         "patch": {k: drafts[r][k] for k in keys}} for r in refs],
                            "partial_plan": {k: first[k] for k in ("intent", "dimensions", "time", "filters", "compare",
                                                                   "order_by", "limit", "assumptions")}}}

    def _show(self, hit) -> str:
        """值的展示文字: 有 value_labels 用标签, 否则用存储值 (同义说法如 “感冒药” 显示为 “感冒类”)。"""
        vl = self.m.dimensions[hit.ref].get("value_labels") or {}
        return "、".join(vl.get(v, v) for v in hit.values) or hit.text

    def _fuzzy_values(self, draft: dict, q: str, linking: Linking, metrics: list[str]) -> dict:
        """维度值模糊匹配 (03 §4 missing value): 字面相近且相似度高 → 直接过滤并写入 assumptions;
        中等相似 → 澄清列出最多 5 个候选。只看从当前指标可达的维度。"""
        filtered = {f["ref"] for f in draft["filters"]}
        for seg in self.residual_segments(q, linking):
            hits = [h for h in self.vectors.search(seg, ["value"], 8)
                    if h.ref not in filtered and _overlap(seg, h.text) >= 0.5
                    and all(self._reachable(mm, h.ref) for mm in metrics)]
            if not hits or hits[0].score < VALUE_CANDIDATE:
                continue
            top = hits[0]
            new = lambda h: {"ref": h.ref, "op": "in", "values": list(h.values)}  # noqa: E731
            clear = len(hits) == 1 or hits[1].score < top.score - 0.05
            if top.score >= VALUE_ACCEPT and clear:
                plan = dict(draft)
                plan["filters"] = draft["filters"] + [new(top)]
                plan["dimensions"] = [d for d in draft["dimensions"] if not (d["ref"] == top.ref and len(top.values) == 1)]
                plan["evidence"] = draft["evidence"] + [{"span": seg, "target": f"{top.ref}={','.join(top.values)}",
                                                         "via": "vector", "score": _score(top)}]
                plan["assumptions"] = draft["assumptions"] + [
                    {"field": "filters", "text": f"“{seg}”按最接近的值理解为 {self.m.label(top.ref)} = {self._show(top)}", "source": "rule"}]
                plan["confidence"] = min(draft["confidence"], 0.75)
                return plan
            opts = [h for h in hits if h.score >= VALUE_CANDIDATE][:5]
            return {**draft, "intent": "clarify", "confidence": 0.4,
                    "evidence": draft["evidence"] + [{"span": seg, "target": f"{h.ref}={','.join(h.values)}",
                                                      "via": "vector", "score": _score(h)} for h in opts],
                    "clarify": {"reason": "missing_value", "question": f"没有找到“{seg}”, 你指的是下面哪一个?",
                                "options": [{"label": f"{self.m.label(h.ref)}：{self._show(h)}",
                                             "patch": {"filters": draft["filters"] + [new(h)]}} for h in opts],
                                "partial_plan": {k: draft[k] for k in ("intent", "metrics", "dimensions", "time", "filters",
                                                                       "compare", "order_by", "limit", "assumptions")}}}
        return draft

    def plan_without_check(self, q, as_of, release_id, linking, tp, metrics, evidence, assumptions, time) -> dict:
        base = self._skeleton(q, release_id)
        assumptions = list(assumptions)
        if time is None:
            time = self._default_time(assumptions)
        dims = self._dims(linking, metrics)
        filters = self._filters(linking, metrics)
        filter_dims = {f["ref"] for f in filters}
        dims = [d for d in dims if not (d in filter_dims and self._single_value(filters, d))]

        compare = []
        if "同比" in q:
            compare.append({"type": "yoy"})
        elif "环比" in q:
            compare.append({"type": "mom"} if time["range"]["type"] in ("relative", "to_date") else {"type": "pop"})
        elif re.search(r"较上期|比上期", q):
            compare.append({"type": "pop"})
        if re.search(r"占比|比重|构成|份额分布|贡献度", q) and dims \
                and all(self.m.metrics[x].get("additivity", "additive") == "additive" for x in metrics):
            compare.append({"type": "share"})

        order_by, limit = [], 100
        m_desc, m_asc = TOP_DESC.search(q), TOP_ASC.search(q)
        if m_asc:
            order_by, limit = [{"ref": metrics[0], "dir": "asc"}], timeparse.cn_int(m_asc.group(1)) or 10
        elif m_desc:
            order_by, limit = [{"ref": metrics[0], "dir": "desc"}], timeparse.cn_int(m_desc.group(1)) or 10
        elif not tp.grain and not re.search(r"各|每|分别|哪些|一些|所有", q) and re.search(r"最高|最多|最大|最好|最低|最少|最差", q):
            order_by = [{"ref": metrics[0], "dir": "asc" if re.search(r"最低|最少|最差", q) else "desc"}]
            limit = 1
        elif re.search(r"最低|最少|最差|垫底", q):
            order_by = [{"ref": metrics[0], "dir": "asc"}]
        elif re.search(r"排名|排行|最高|最多|最好|哪个.*最", q) or dims:
            order_by = [{"ref": metrics[0], "dir": "desc"}]
            if not re.search(r"排名|排行|最高|最多|最好", q) and dims and not tp.grain:
                assumptions.append({"field": "order_by", "text": f"按{self.m.label(metrics[0])}从高到低排序", "source": "default"})
        if tp.grain:
            tdim = self.m.metric_time_dimension(self.m.atomic_metrics(metrics[0])[0])
            order_by = [{"ref": tdim, "dir": "asc"}] if not order_by or not dims else order_by

        unlinked = self._unlinked_ratio(q, linking, tp)
        confidence = round(max(0.5, 0.95 - unlinked), 2)
        # 问题要求“拆分/排行”但规则没找到分组维度: 交给大模型 (混合模式下)
        if not dims and not tp.grain and BREAKDOWN.search(q):
            confidence = min(confidence, 0.6)
        return {**base, "intent": "metric_query",
                "metrics": [{"ref": r} for r in metrics], "dimensions": [{"ref": d} for d in dims],
                "time": time, "filters": filters, "compare": compare, "order_by": order_by, "limit": limit,
                "assumptions": assumptions, "evidence": evidence,
                "confidence": confidence}

    def _suspicious_metric_spans(self, q: str, linking: Linking) -> list[tuple[str, str, str]]:
        """指标片段紧贴着未识别的汉字 → (span, 疑似完整说法, 指标 ref)。"""
        nq = normalize(q)
        covered = self._covered(q, linking)
        out = []
        for l in linking.links:
            ref = next((t.ref for t in l.targets if t.kind == "metric"), None)
            if not ref:
                continue
            # 向左收集紧贴的未识别汉字 (最多 3 个), 例如 “含税收入” 中的 “含税”
            before, k = "", l.start - 1
            while k >= 0 and len(before) < 3 and k not in covered and "\u4e00" <= nq[k] <= "\u9fff" and nq[k] not in BEFORE_OK:
                before, k = nq[k] + before, k - 1
            after = nq[l.end:]
            bad_before = bool(before)
            bad_after = bool(after) and l.end not in covered and "\u4e00" <= after[0] <= "\u9fff" and not AFTER_OK.match(after)
            if bad_before or bad_after:
                word = before + l.span + (after[:2] if bad_after else "")
                out.append((l.span, word, ref))
        return out

    # ------------------------------------------------------------------ pieces
    def _skeleton(self, q: str, release_id: int) -> dict:
        return {"version": "1.0", "intent": "metric_query", "question": q, "release_id": release_id,
                "metrics": [], "dimensions": [], "time": None, "filters": [], "compare": [], "having": [],
                "order_by": [], "limit": 100, "detail": None, "clarify": None, "reject": None,
                "assumptions": [], "evidence": [], "confidence": 0.8}

    def _default_time(self, assumptions: list) -> dict:
        assumptions.append({"field": "time", "text": "未指定时间, 默认本年至今", "source": "default"})
        return {"dimension": None, "range": {"type": "to_date", "unit": "year"}, "grain": None}

    def _metrics(self, linking: Linking) -> list[str]:
        out = []
        for l in linking.links:
            for t in l.targets:
                if t.kind == "metric" and t.ref not in out:
                    out.append(t.ref)
        return out

    def _dims(self, linking: Linking, metrics: list[str]) -> list[str]:
        out = []
        for l in linking.links:
            cands = [t for t in l.targets if t.kind == "dimension"]
            if not cands or any(t.kind in ("value", "metric") for t in l.targets):
                continue
            ok = [t.ref for t in cands if all(self.m.dimension_allowed(mm, t.ref) for mm in metrics)] if metrics else [cands[0].ref]
            if ok and ok[0] not in out and self.m.dimensions[ok[0]]["type"] != "time":
                out.append(ok[0])
        return out[:4]

    def _filters(self, linking: Linking, metrics: list[str]) -> list[dict]:
        by_dim: dict[str, list] = {}
        for l in linking.links:
            vals = [t for t in l.targets if t.kind == "value"]
            if not vals:
                continue
            ok = [t for t in vals if not metrics or all(self._reachable(mm, t.ref) for mm in metrics)] or vals
            t = ok[0]
            lst = by_dim.setdefault(t.ref, [])
            for v in t.values:
                if v not in lst:
                    lst.append(v)
        return [{"ref": d, "op": "in", "values": v} for d, v in by_dim.items()]

    def _reachable(self, metric: str, dim: str) -> bool:
        ds = self.m.dimensions[dim]["dataset"]
        return all(self.m.path(self.m.metric_dataset(a), ds) is not None for a in self.m.atomic_metrics(metric))

    @staticmethod
    def _single_value(filters, dim) -> bool:
        return any(f["ref"] == dim and len(f["values"]) == 1 for f in filters)

    def _ev(self, l) -> dict:
        t: Target = l.targets[0]
        if t.kind == "value":
            return {"span": l.span, "target": f"{t.ref}={','.join(map(str, t.values))}", "via": t.via, "score": 1.0}
        if t.kind == "ambiguous":
            return {"span": l.span, "target": "|".join(t.options), "via": "ambiguous", "score": 0.5}
        return {"span": l.span, "target": t.ref, "via": t.via, "score": 1.0}

    def _suggest(self, q: str) -> list[str]:
        labels = [m["label"] for m in self.m.metrics.values()]
        words = re.findall(r"[一-龥]{2,}", q)
        out = []
        for w in words:
            for s in difflib.get_close_matches(w, labels, n=2, cutoff=0.3):
                if s not in out:
                    out.append(s)
        return out[:3] or labels[:3]

    def _unlinked_ratio(self, q, linking, tp) -> float:
        covered = sum(l.end - l.start for l in linking.links) + sum(len(s) for s in tp.spans)
        core = len(re.sub(r"[的了吗呢?？,，。各每按个是多少怎么样和与及上下年月日周季度今去最近前后]", "", q)) or 1
        return max(0.0, min(0.4, (core - covered) / core * 0.4))

    # ------------------------------------------------------------------ detail / follow-up
    def _detail(self, q, base, ds, linking, time, evidence, assumptions) -> dict:
        fields = self.m.datasets[ds].get("detail_fields") or [
            r for r, d in self.m.dimensions.items() if d["dataset"] == ds][:6]
        filters = []
        for l in linking.links:
            for t in l.targets:
                if t.kind == "value" and self.m.path(ds, self.m.dimensions[t.ref]["dataset"]) is not None:
                    filters.append({"ref": t.ref, "op": "in", "values": list(t.values)})
                    break
        return {**base, "intent": "detail_query", "time": time, "filters": filters,
                "detail": {"entity": ds, "fields": fields, "max_rows": 200},
                "evidence": evidence, "assumptions": assumptions, "confidence": 0.85}

    def _followup(self, q, prev: dict, linking, tp, base) -> dict:
        plan = {**prev["plan"], "question": q}
        new_filters = self._filters(linking, [m["ref"] for m in plan.get("metrics", [])])
        normalized = prev["question"]
        filters = [f for f in plan.get("filters", [])]
        for nf in new_filters:
            old = next((f for f in filters if f["ref"] == nf["ref"]), None)
            if old:
                for ov in old["values"]:
                    normalized = normalized.replace(str(ov), "、".join(map(str, nf["values"])))
                filters = [nf if f is old else f for f in filters]
            else:
                filters.append(nf)
                normalized = normalized + f"（{self.m.label(nf['ref'])}={'、'.join(map(str, nf['values']))}）"
        plan["filters"] = filters
        new_dims = self._dims(linking, [m["ref"] for m in plan.get("metrics", [])])
        if new_dims:
            plan["dimensions"] = [{"ref": d} for d in new_dims]
        if tp.range:
            plan["time"] = {"dimension": None, "range": tp.range, "grain": tp.grain}
            normalized += f"（时间改为{''.join(tp.spans)}）"
        plan["evidence"] = [self._ev(l) for l in linking.links]
        plan["assumptions"] = [{"field": "question", "text": f"理解为：{normalized}", "source": "rule"}]
        plan["confidence"] = 0.8
        plan["_normalized_question"] = normalized
        return plan


def _overlap(seg: str, text: str) -> float:
    """片段里有多少汉字出现在候选值中 (字面锚点, 防止 “怎么样” 之类被语义相似度误配成某个值)。"""
    han = [c for c in seg if "\u4e00" <= c <= "\u9fff"] or list(seg)
    return sum(c in text for c in han) / len(han)


def _score(h) -> float:
    return round(min(1.0, max(0.0, h.score)), 3)
