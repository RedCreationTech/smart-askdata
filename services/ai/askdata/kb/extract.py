"""从资料中提取口径建议 (01 §7.3): 对照语义层已有的指标与维度, 请大模型找出
  - synonyms:    资料里对已有指标/维度的其他叫法 (“营业收入” → 销售收入);
  - definitions: 已有指标的口径说明 (资料比现有说明更完整或不同);
  - new_metrics: 资料里定义了、语义层还没有的指标 (名称 + 口径说明 + 别称), 只作为候选, 由建模师新建。
每条都带出处 (片段编号 n 与原文 quote)。这里只做 “接地” 检查: 同义词说法与新指标名称必须在所引片段的原文里出现,
引用的对象必须存在; 与工作区现有词条是否重复/冲突由 Core 判断, 最终由建模师确认 (ADR-013 / ADR-019)。
"""
from __future__ import annotations

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable

import httpx

from askdata.planner import llm as llm_mod

log = logging.getLogger("askdata.kb")

PROMPT_VERSION = "kb_extract@1"
BATCH_CHARS = 6000
PARALLEL = 4
MAX_CHUNKS = 300

SYSTEM = """你是企业数据建模助手。阅读公司资料片段, 对照语义层里已有的指标和维度 (objects), 找出可以补充到语义层的三类内容:
1. synonyms: 资料里对已有指标或维度的其他叫法。只在资料明确表明指的是同一个口径时给出 (如 “也称…”“即…”“简称…”);
   不要给已有的名称或已有的同义词; 说法 2–12 个字, 必须是资料原文里出现的词。target 填已有对象的 ref。
2. definitions: 已有指标的口径说明 (计算方法、统计范围、统计日期、包含/不包含什么), 按资料原意写成 1–2 句话 (不超过 120 字);
   只在资料比现有说明 (definition) 更完整或不一致时给出。
3. new_metrics: 资料里有明确计算方法、但语义层还没有的业务指标: 名称 (资料原文中的叫法)、口径说明、资料里的其他叫法。
每条都给出依据: n (资料片段编号) 与 quote (资料原文, 不超过 60 字)。拿不准的不要给, 宁缺毋滥。
只输出 JSON: {"synonyms": [{"text": "", "target": "", "n": 1, "quote": ""}],
 "definitions": [{"ref": "", "text": "", "n": 1, "quote": ""}],
 "new_metrics": [{"label": "", "definition": "", "synonyms": [], "n": 1, "quote": ""}]}"""

_WS = re.compile(r"\s+")


def _norm(s: str) -> str:
    return _WS.sub("", s or "")


def _batches(chunks: list[dict]) -> Iterable[list[dict]]:
    cur: list[dict] = []
    size = 0
    for c in chunks:
        n = len(c.get("content") or "")
        if cur and size + n > BATCH_CHARS:
            yield cur
            cur, size = [], 0
        cur.append(c)
        size += n
    if cur:
        yield cur


def _quote(content: str, quote, anchor: str = "") -> str:
    """模型给的原文若确实出自片段就用它, 否则取片段里包含 anchor 的那句话。"""
    if isinstance(quote, str) and quote.strip() and _norm(quote) in _norm(content):
        return quote.strip()[:80]
    for sent in re.split(r"(?<=[。！？!?；;\n])", content):
        if anchor and anchor in sent:
            return sent.strip()[:80]
    return content.strip()[:60]


def _objects_prompt(objects: dict) -> dict:
    return {
        "metrics": [{k: v for k, v in {"ref": m["ref"], "label": m.get("label"), "synonyms": m.get("synonyms") or None,
                                       "definition": m.get("definition") or None}.items() if v}
                    for m in objects.get("metrics") or []],
        "dimensions": [{k: v for k, v in {"ref": d["ref"], "label": d.get("label"), "synonyms": d.get("synonyms") or None}.items() if v}
                       for d in objects.get("dimensions") or []],
    }


def suggest(client: llm_mod.LLMClient, chunks: list[dict], objects: dict) -> dict:
    """chunks: [{n, title, location, content}]; objects: {metrics: [{ref, label, synonyms, definition}], dimensions: [...]}
    → {synonyms, definitions, new_metrics, llm_calls, batches, failed_batches}"""
    chunks = chunks[:MAX_CHUNKS]
    by_n = {c["n"]: c for c in chunks}
    refs = {m["ref"] for m in objects.get("metrics") or []} | {d["ref"] for d in objects.get("dimensions") or []}
    metric_refs = {m["ref"] for m in objects.get("metrics") or []}
    ctx = _objects_prompt(objects)

    def one(batch: list[dict]):
        user = json.dumps({"objects": ctx, "chunks": [{"n": c["n"], "title": c.get("title"), "location": c.get("location"),
                                                       "content": c["content"]} for c in batch]}, ensure_ascii=False)
        try:
            return llm_mod.timed_call(client, "kb_extract", PROMPT_VERSION, "", SYSTEM, user)
        except (llm_mod.LLMError, httpx.HTTPError, KeyError, ValueError) as e:
            log.warning("口径建议提取失败 (一批): %s", e)
            return None

    batches = list(_batches(chunks))
    if len(batches) <= 1:
        results = [one(b) for b in batches]
    else:
        with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
            results = list(pool.map(one, batches))
    syn: dict[tuple, dict] = {}
    defs: dict[str, dict] = {}
    news: dict[str, dict] = {}
    calls = []
    for r in results:
        if r is None:
            continue
        obj, call = r
        calls.append(call.to_dict())
        for x in obj.get("synonyms") or []:
            if not isinstance(x, dict):
                continue
            text, target, c = str(x.get("text") or "").strip(), x.get("target"), by_n.get(x.get("n"))
            if not (text and 2 <= len(text) <= 12 and target in refs and c and text in c["content"]):
                continue
            syn.setdefault((text, target), {"text": text, "target": target, "n": c["n"], "quote": _quote(c["content"], x.get("quote"), text)})
        for x in obj.get("definitions") or []:
            if not isinstance(x, dict):
                continue
            ref, text, c = x.get("ref"), str(x.get("text") or "").strip(), by_n.get(x.get("n"))
            if not (ref in metric_refs and text and c):
                continue
            if ref not in defs or len(text) > len(defs[ref]["text"]):
                defs[ref] = {"ref": ref, "text": text[:200], "n": c["n"], "quote": _quote(c["content"], x.get("quote"))}
        for x in obj.get("new_metrics") or []:
            if not isinstance(x, dict):
                continue
            label, c = str(x.get("label") or "").strip(), by_n.get(x.get("n"))
            if not (label and len(label) <= 20 and c and label in c["content"]):
                continue
            syns = [s.strip() for s in (x.get("synonyms") or []) if isinstance(s, str) and s.strip() and s.strip() != label
                    and len(s.strip()) <= 12 and any(s.strip() in cc["content"] for cc in chunks)]
            if label not in news:
                news[label] = {"label": label, "definition": str(x.get("definition") or "").strip()[:200],
                               "synonyms": list(dict.fromkeys(syns)), "n": c["n"], "quote": _quote(c["content"], x.get("quote"), label)}
    return {"synonyms": list(syn.values()), "definitions": list(defs.values()), "new_metrics": list(news.values()),
            "llm_calls": calls, "batches": len(batches), "failed_batches": sum(1 for r in results if r is None)}
