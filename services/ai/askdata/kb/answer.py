"""按资料回答 (文档问答): 只依据 Core 传来的资料片段 (知识库检索结果, 以及语义模型里的指标口径说明) 作答,
每个事实标注出处 [n]。

- 大模型: 资料不足以回答时返回 found=false (Core 退回原来的处理: 拒答/澄清/查数); 回答里出现的数字必须能在资料里找到,
  引用编号必须在资料范围内, 否则改用摘录;
- 没有大模型 (或调用失败): 从最相关的片段里摘出与问题关键词最匹配的 1–2 句原文, 同样标注出处;
  只有检索得分足够高 (strong) 时才算找到。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Optional

import httpx

from askdata.kb import text as kt
from askdata.planner import llm as llm_mod

log = logging.getLogger("askdata.kb")

PROMPT_VERSION = "kb_answer@1"

SYSTEM = """你是企业内部的资料助手, 只根据给出的资料片段回答员工的问题。
要求:
- 用简洁的中文直接回答 (一般 1–4 句; 多个条目时可以用 “1. … 2. …”), 先给结论。
- 只使用资料里的内容, 不要补充资料里没有的规定、数字或推测; 资料之间有出入时如实说明。
- 每句话后用 [编号] 标注依据的资料, 编号对应资料片段的 n, 可以标多个, 如 [1][3]。
- 资料不能回答这个问题时 (例如问的是某个数据的具体数值, 而资料只有定义), found 设为 false, text 用一句话说明资料里有什么、缺什么。
只输出 JSON: {"found": true 或 false, "text": "回答", "cited": [用到的编号]}"""

_CITE = re.compile(r"\[(\d{1,2})\]")
_NUM = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)")
_SENT = re.compile(r"(?<=[。！？!?；;\n])")


def _norm_num(s: str) -> str:
    s = s.rstrip("0").rstrip(".") if "." in s else s
    return s


def numbers_in(text: str) -> set[str]:
    return {_norm_num(m.group(1)) for m in _NUM.finditer(_CITE.sub(" ", text.replace(",", "")))}


def numbers_supported(text: str, sources: list[dict]) -> bool:
    """回答里的数字 (去掉引用编号与千分位) 都要在资料中出现过; 1–10 的小整数 (条目序号等) 不检查。"""
    have: set[str] = set()
    for s in sources:
        have |= numbers_in(s.get("content") or "")
        have |= numbers_in(s.get("title") or "") | numbers_in(s.get("location") or "")
    for n in numbers_in(text):
        if n.isdigit() and int(n) <= 10:
            continue
        if n not in have:
            return False
    return True


def _source_prompt(s: dict) -> dict:
    out = {"n": s["n"], "title": s.get("title") or "", "content": (s.get("content") or "")[:1500]}
    if s.get("location"):
        out["location"] = s["location"]
    return out


def extractive(question: str, sources: list[dict]) -> dict:
    """没有大模型时: 在第一个 strong 片段里挑出关键词覆盖最高的 1–2 句原文。"""
    top = next((s for s in sources if s.get("strong")), None)
    if top is None:
        return {"found": False, "text": "", "cited": [], "mode": "extractive"}
    q = kt.query_tokens(question)
    sents = [x.strip() for part in (top.get("content") or "").split("\n") for x in _SENT.split(part) if x.strip()]
    # 标题行 (短、没有句末标点) 不单独作为回答
    sents = [x for x in sents if len(x) > 12 or x[-1] in "。！？!?；;"] or sents
    weights = {t: 1.0 for t in q}
    ranked = sorted(range(len(sents)), key=lambda i: -kt.coverage(q, kt.doc_tokens(sents[i]), weights)[0])
    pick = sorted(ranked[:2]) if len(sents) > 1 else [0]
    body = "".join(sents[i] if sents[i][-1] in "。！？!?；;" else sents[i] + "。" for i in pick)
    return {"found": True, "text": f"{body}[{top['n']}]", "cited": [top["n"]], "mode": "extractive"}


def answer(client: Optional[llm_mod.LLMClient], question: str, sources: list[dict]) -> dict:
    """sources: [{n, title, location?, content, strong?, kind?}] → {found, text, cited, mode, llm_calls, number_check?}"""
    if not sources:
        return {"found": False, "text": "", "cited": [], "mode": "none", "llm_calls": []}
    if client is None:
        return {**extractive(question, sources), "llm_calls": []}
    user = json.dumps({"question": question, "sources": [_source_prompt(s) for s in sources]}, ensure_ascii=False)
    try:
        obj, call = llm_mod.timed_call(client, "kb_answer", PROMPT_VERSION, "", SYSTEM, user)
    except (llm_mod.LLMError, httpx.HTTPError, KeyError, ValueError) as e:
        log.warning("文档问答模型失败, 改用摘录: %s", e)
        return {**extractive(question, sources), "llm_calls": [], "llm_error": str(e)[:200]}
    calls = [call.to_dict()]
    found = obj.get("found") is True
    text = obj.get("text") if isinstance(obj.get("text"), str) else ""
    ns = {s["n"] for s in sources}
    cited_in_text = [int(x) for x in _CITE.findall(text)]
    if found:
        bad = [n for n in cited_in_text if n not in ns]
        if bad or not cited_in_text or not text.strip():
            log.info("文档问答: 引用不合规 (%s), 改用摘录", bad or "没有引用")
            return {**extractive(question, sources), "llm_calls": calls, "citation_check": "failed"}
        if not numbers_supported(text, sources):
            log.info("文档问答: 回答中的数字在资料里找不到, 改用摘录")
            return {**extractive(question, sources), "llm_calls": calls, "number_check": "failed"}
    cited = list(dict.fromkeys(n for n in cited_in_text if n in ns))
    return {"found": found, "text": text.strip(), "cited": cited, "mode": "llm", "llm_calls": calls}
