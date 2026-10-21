"""中文时间表达式规则解析 (ADR-010: 规则优先)。

输出 QueryPlan.time 的 range / grain, 以及命中的原文片段。不依赖 LLM, 结果确定。
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Optional

CN_NUM = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
          "十一": 11, "十二": 12}
UNIT = {"天": "day", "日": "day", "周": "week", "星期": "week", "个月": "month", "月": "month",
        "个季度": "quarter", "季度": "quarter", "季": "quarter", "年": "year"}


def cn_int(s: str) -> Optional[int]:
    s = s.strip()
    if s.isdigit():
        return int(s)
    if s in CN_NUM:
        return CN_NUM[s]
    m = re.fullmatch(r"([一二三四五六七八九])?十([一二三四五六七八九])?", s)
    if m:
        return (CN_NUM[m.group(1)] if m.group(1) else 1) * 10 + (CN_NUM[m.group(2)] if m.group(2) else 0)
    return None


NUM = r"(\d+|[一二两三四五六七八九十]+)"


@dataclass
class TimeParse:
    range: Optional[dict] = None
    grain: Optional[str] = None
    spans: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)


RELATIVE_WORDS = [
    # (正则, range 构造)
    (r"上上个?月", lambda m: _rel("month", -2, 1)),
    (r"上个?月", lambda m: _rel("month", -1, 1)),
    (r"(本|这个?|当)月(至今|以来|到现在)?", lambda m: _td("month") if m.group(2) else _rel("month", 0, 1)),
    (r"上个?季度|上季", lambda m: _rel("quarter", -1, 1)),
    (r"(本|这个?|当)季度?(至今|以来)?", lambda m: _td("quarter") if m.group(2) else _rel("quarter", 0, 1)),
    (r"(今年|本年|当年)(至今|以来|到现在)?", lambda m: _td("year")),
    (r"去年(全年)?|上一?年", lambda m: _rel("year", -1, 1)),
    (r"前年", lambda m: _rel("year", -2, 1)),
    (r"上个?(周|星期)", lambda m: _rel("week", -1, 1)),
    (r"(本|这)(周|星期)", lambda m: _td("week")),
    (r"昨天|昨日", lambda m: _rel("day", -1, 1)),
    (r"今天|今日", lambda m: _rel("day", 0, 1)),
    (r"(近|最近|过去)" + NUM + r"(个月|天|日|周|个季度|年)",
     lambda m: _rel(UNIT[m.group(3)], -cn_int(m.group(2)), cn_int(m.group(2)))),
]


def _rel(unit, offset, count):
    return {"type": "relative", "unit": unit, "offset": offset, "count": count}


def _td(unit):
    return {"type": "to_date", "unit": unit}


def _abs(start: dt.date, end: dt.date):
    return {"type": "absolute", "start": start.isoformat(), "end": end.isoformat()}


def parse(question: str, as_of: dt.date) -> TimeParse:
    q = question
    out = TimeParse()

    # 1) 明确的年月: 2026年8月 / 2025年
    m = re.search(r"(\d{4})\s*年\s*" + NUM + r"\s*月(份)?", q)
    if m:
        y, mo = int(m.group(1)), cn_int(m.group(2))
        if mo and 1 <= mo <= 12:
            start = dt.date(y, mo, 1)
            out.range = _abs(start, _next_month(start))
            out.spans.append(m.group(0))
    # 2) 季度: Q2 / 第二季度 / 二季度
    if out.range is None:
        m = re.search(r"(?:(\d{4})\s*年\s*)?(?:[Qq]([1-4])|第?([一二三四1-4])季度)", q)
        if m and not re.search(r"(上|本|这)个?季度?", q):
            qn = int(m.group(2)) if m.group(2) else cn_int(m.group(3))
            y = int(m.group(1)) if m.group(1) else as_of.year
            start = dt.date(y, (qn - 1) * 3 + 1, 1)
            if not m.group(1) and start > as_of:
                start = start.replace(year=y - 1)
                out.assumptions.append(f"第{qn}季度按最近一个已发生的 {start.year} 年理解")
            end = dt.date(start.year + (1 if qn == 4 else 0), 1 if qn == 4 else start.month + 3, 1)
            out.range = _abs(start, end)
            out.spans.append(m.group(0))
    if out.range is None:
        m = re.search(r"(\d{4})\s*年(?!\s*\d|\s*[一二三四五六七八九十Qq第])", q)
        if m:
            y = int(m.group(1))
            out.range = _abs(dt.date(y, 1, 1), dt.date(y + 1, 1, 1))
            out.spans.append(m.group(0))
    # 3) 相对表达
    if out.range is None:
        for pat, fn in RELATIVE_WORDS:
            m = re.search(pat, q)
            if m:
                out.range = fn(m)
                out.spans.append(m.group(0))
                if m.group(0).startswith(("近", "最近", "过去")) and out.range["unit"] != "day":
                    out.assumptions.append(f"“{m.group(0)}”按最近 {out.range['count']} 个完整{_unit_cn(out.range['unit'])}理解 (不含当前{_unit_cn(out.range['unit'])})")
                break
    # 4) 只有月份: 8月份 / 八月
    if out.range is None:
        m = re.search(r"(?<![\d年])" + NUM + r"\s*月(份)?(?![度])", q)
        if m and not re.search(r"个月", m.group(0)):
            mo = cn_int(m.group(1))
            if mo and 1 <= mo <= 12:
                y = as_of.year if mo <= as_of.month else as_of.year - 1
                start = dt.date(y, mo, 1)
                out.range = _abs(start, _next_month(start))
                out.spans.append(m.group(0))
                if y != as_of.year:
                    out.assumptions.append(f"{mo}月按 {y} 年理解")
    # 5) 单独的“最近”
    if out.range is None and re.search(r"最近|近期|近来", q):
        out.range = _td("month")
        out.spans.append("最近")
        out.assumptions.append("“最近”按本月至今理解")

    # 粒度
    words = {"天": "day", "日": "day", "周": "week", "月": "month", "季度": "quarter", "季": "quarter", "年": "year",
             "月度": "month", "年度": "year"}
    gm = re.search(r"(?:每|按|逐|分)个?(天|日|周|月|季度|季|年)", q) or \
        re.search(r"(月度|季度|年度)(?:趋势|走势|变化|对比)", q) or re.search(r"(日|周|月)(?:趋势|走势)", q)
    if gm:
        out.grain = words[gm.group(1)]
        out.spans.append(gm.group(0))
    elif re.search(r"趋势|走势", q) and out.range:
        unit = out.range.get("unit") or "month"
        out.grain = {"year": "month", "quarter": "month", "month": "day", "week": "day", "day": "day"}.get(unit, "month")
        out.assumptions.append(f"趋势按{_unit_cn(out.grain)}展示")
    return out


def _next_month(d: dt.date) -> dt.date:
    return dt.date(d.year + (d.month // 12), d.month % 12 + 1, 1)


def _unit_cn(u: str) -> str:
    return {"day": "天", "week": "周", "month": "月", "quarter": "季度", "year": "年"}[u]
