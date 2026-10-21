"""检索用的文字处理: 关键词切分 (中文双字 + 西文单词) 与问法判断 (知识类问题 / 数据问题)。

不引入分词词典: 中文用相邻两字 (bigram) 做关键词, 对口径手册、制度文件这类用语固定的资料足够,
也不会因为词典里没有 “回款率” 这类行业词而漏掉。
"""
from __future__ import annotations

import math
import re
from typing import Iterable

# 问句里的虚词与疑问词: 先按它们把问题切成几段, 再在段内取双字, 避免 “率的” 这类跨词的双字
_STOP = sorted([
    "请问", "请帮我", "帮我", "麻烦", "告诉我", "想知道", "我想", "我们", "你们", "公司", "一下", "一些",
    "什么是", "是什么", "什么", "是指", "指的是", "意思", "怎么样", "怎么", "如何", "怎样", "为什么", "为何",
    "哪些", "哪个", "哪里", "多少", "是否", "可以", "能否", "能不能", "有没有", "需要", "应该", "目前", "现在",
    "吗", "呢", "吧", "么", "啊", "的", "了", "是", "和", "与", "及", "或", "在", "对", "中", "为", "有", "要",
    "被", "把", "就", "都", "也", "还", "请", "按照", "按", "关于", "对于",
], key=len, reverse=True)
_STOP_RE = re.compile("|".join(re.escape(s) for s in _STOP))
_CJK_RUN = re.compile(r"[㐀-鿿]+")
_WORD = re.compile(r"[a-z][a-z0-9_\-]*|\d+(?:\.\d+)?%?")
_CJK = re.compile(r"[㐀-鿿]")


def _grams(run: str) -> list[str]:
    if len(run) == 1:
        return [run]
    return [run[i:i + 2] for i in range(len(run) - 1)]


def query_tokens(q: str) -> list[str]:
    """问题 → 关键词 (去重保序): 按虚词/疑问词切段, 段内取双字; 单字段保留单字; 西文单词与数字小写。"""
    q = (q or "").lower()
    out: list[str] = []
    for seg in _STOP_RE.split(q):
        for run in _CJK_RUN.findall(seg):
            out += _grams(run)
        out += _WORD.findall(seg)
    return list(dict.fromkeys(out))


def doc_tokens(text: str) -> frozenset:
    """片段 → 关键词集合: 所有双字与单字 (供单字关键词匹配), 西文单词与数字。"""
    t = (text or "").lower()
    toks: set[str] = set()
    for run in _CJK_RUN.findall(t):
        toks.update(_grams(run))
        toks.update(run)
    toks.update(_WORD.findall(t))
    return frozenset(toks)


def idf(tokens: Iterable[str], docs: list[frozenset]) -> dict[str, float]:
    n = len(docs)
    return {t: math.log(1 + (n + 1) / (1 + sum(1 for d in docs if t in d))) for t in tokens}


def coverage(q: list[str], d: frozenset, weights: dict[str, float]) -> tuple[float, list[str]]:
    """加权覆盖率: 问题关键词有多少 (按 idf 加权) 出现在片段里 → (0..1, 命中的关键词)。"""
    total = sum(weights.get(t, 1.0) for t in q)
    if not total:
        return 0.0, []
    hit = [t for t in q if t in d]
    return sum(weights.get(t, 1.0) for t in hit) / total, hit


# ---------------------------------------------------------------------------- 问法
# 明确在问 “是什么 / 怎么算 / 有什么规定”: 知识类问题, 资料里有答案时直接按资料回答
_KNOWLEDGE = re.compile(
    r"(什么是|何为|何谓|是指什么|指的是什么|指什么|是什么意思|什么意思|啥意思|的含义|的定义|怎么定义|如何定义|"
    r"怎么算|如何算|怎么计算|如何计算|计算方法|计算公式|公式是|计算口径|统计口径|的口径|口径是|什么口径|"
    r"有什么规定|有哪些规定|规定是|政策是|制度是|流程是|什么流程|怎么办理|如何办理|怎么申请|如何申请|"
    r"标准是什么|标准是多少|什么标准|要求是什么|有什么要求|注意事项|介绍一下|解释一下|说明一下)")
# 明显是要数据: 排名/趋势/时间范围/按…分组 (只有 “多少” 时不一定: “A 级客户折扣上限是多少” 问的是规则)
_DATA = re.compile(
    r"(排名|排行|前\s*\d+|top\s*\d+|最高|最低|最多|最少|最好|最差|趋势|同比|环比|占比|增长|下降|"
    r"按.{1,8}(分|看|统计|拆)|每(天|日|周|月|季|年)|今年|去年|前年|本月|上月|上个月|本季|上季|本周|上周|近\s*\d+|最近|"
    r"\d{4}\s*年|\d{1,2}\s*月|汇总|合计|总共|总计|明细|列出|清单)", re.I)
# 可能是知识类: 有疑问/规则类字眼, 但也可能是数据问题 (交给规划结果一起判断)
_MAYBE = re.compile(r"(多少|几个|几家|几笔|几天|是什么|是啥|有哪些|怎么|如何|怎样|为何|规则|规定|政策|制度|流程|标准|要求|条件|办法|说明)")


def question_kind(q: str) -> str:
    """knowledge (明确的知识类问法) | data (明显要数据) | maybe (其他)。"""
    q = q or ""
    if _KNOWLEDGE.search(q):
        return "knowledge"
    if _DATA.search(q):
        return "data"
    if _MAYBE.search(q):
        return "maybe"
    return "data"


def has_cjk(s: str) -> bool:
    return bool(_CJK.search(s or ""))
