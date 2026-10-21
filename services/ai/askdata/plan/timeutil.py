"""时间区间解析 (02 §2.1)。Core (askdata.plan.time) 实现同一语义, 由 contracts/time/cases.json 保证一致。

所有区间左闭右开 [start, end)。周从周一开始, 季度为自然季度。
- relative: 以 as_of 所在周期的起点为锚, start = 锚 + offset 个单位, end = start + count 个单位。
  上个月 = (month, -1, 1); 近三个完整月 = (month, -3, 3); 本月 = (month, 0, 1)
- to_date:  start = as_of 所在周期起点, end = as_of + 1 天 (含当天)
- absolute: 原样
- all:      None
"""
from __future__ import annotations

import calendar
import datetime as dt
from typing import Optional

Window = tuple[dt.date, dt.date]


def add_months(d: dt.date, n: int) -> dt.date:
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    m += 1
    return dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def unit_start(d: dt.date, unit: str) -> dt.date:
    if unit == "day":
        return d
    if unit == "week":
        return d - dt.timedelta(days=d.weekday())
    if unit == "month":
        return d.replace(day=1)
    if unit == "quarter":
        return dt.date(d.year, (d.month - 1) // 3 * 3 + 1, 1)
    if unit == "year":
        return dt.date(d.year, 1, 1)
    raise ValueError(f"unknown unit {unit}")


def shift(d: dt.date, unit: str, n: int) -> dt.date:
    if unit == "day":
        return d + dt.timedelta(days=n)
    if unit == "week":
        return d + dt.timedelta(weeks=n)
    if unit == "month":
        return add_months(d, n)
    if unit == "quarter":
        return add_months(d, 3 * n)
    if unit == "year":
        return add_months(d, 12 * n)
    raise ValueError(f"unknown unit {unit}")


def resolve(range_: dict, as_of: dt.date) -> Optional[Window]:
    t = range_["type"]
    if t == "all":
        return None
    if t == "absolute":
        return _date(range_["start"]), _date(range_["end"])
    unit = range_["unit"]
    anchor = unit_start(as_of, unit)
    if t == "to_date":
        return anchor, as_of + dt.timedelta(days=1)
    if t == "relative":
        start = shift(anchor, unit, int(range_["offset"]))
        return start, shift(start, unit, int(range_["count"]))
    raise ValueError(f"unknown range type {t}")


def compare_window(kind: str, window: Window, range_: dict) -> Window:
    """同比/环比/上期 的对比区间。"""
    start, end = window
    if kind == "yoy":
        return add_months(start, -12), add_months(end, -12)
    if kind == "mom":
        unit = range_.get("unit")
        if not unit:
            raise ValueError("mom requires relative/to_date range")
        return shift(start, unit, -1), shift(end, unit, -1)
    if kind == "pop":
        length = end - start
        return start - length, start
    raise ValueError(kind)


def _date(v) -> dt.date:
    return v if isinstance(v, dt.date) else dt.date.fromisoformat(str(v))
