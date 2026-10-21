"""结果集比较 (07 §4): 系统结果 vs 黄金 SQL 结果。列按位置对齐 (黄金 SQL 按 维度→指标→对比列 的顺序书写)。"""
from __future__ import annotations

import datetime as dt
import decimal
from typing import Any, Optional


def norm(v: Any, tol: float) -> Any:
    if isinstance(v, decimal.Decimal):
        v = float(v)
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return round(float(v) / tol) * tol if tol else float(v)
    if isinstance(v, dt.datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, str) and len(v) >= 19 and v[10] == "T":
        return v.replace("T", " ", 1)
    return v


def _close(a, b, tol: float) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(float(a) - float(b)) <= max(tol, 1e-9) * 1.0001 + abs(float(b)) * 1e-9
    return norm(a, 0) == norm(b, 0)


def rows_equal(r1, r2, tol) -> bool:
    return len(r1) == len(r2) and all(_close(a, b, tol) for a, b in zip(r1, r2))


def compare(actual: list[list], expected: list[list], mode: str = "ordered", tol: float = 1e-4,
            ties: Optional[str] = None, key: Optional[list[int]] = None,
            sort_cols: Optional[list[int]] = None) -> tuple[bool, str]:
    """返回 (是否一致, 差异说明)。sort_cols: 排序依据的列下标 (用于并列放宽)。"""
    if actual and expected and len(actual[0]) != len(expected[0]):
        return False, f"列数不同: {len(actual[0])} vs {len(expected[0])}"
    if len(actual) != len(expected):
        return False, f"行数不同: {len(actual)} vs {len(expected)}"
    if mode == "set":
        k = key or list(range(len(expected[0]) if expected else 0))
        sa = sorted(actual, key=lambda r: [str(norm(r[i], tol)) for i in k])
        se = sorted(expected, key=lambda r: [str(norm(r[i], tol)) for i in k])
        for a, e in zip(sa, se):
            if not rows_equal(a, e, tol):
                return False, f"行不一致: {a} vs {e}"
        return True, ""
    if not ties or not sort_cols:
        for i, (a, e) in enumerate(zip(actual, expected)):
            if not rows_equal(a, e, tol):
                return False, f"第 {i + 1} 行不一致: {a} vs {e}"
        return True, ""
    # 并列放宽: 按排序键分组
    sk = lambda r: tuple(norm(r[i], tol) for i in sort_cols)  # noqa: E731
    for i, (a, e) in enumerate(zip(actual, expected)):
        if not all(_close(a[j], e[j], tol) for j in sort_cols):
            return False, f"第 {i + 1} 行排序键不一致: {a} vs {e}"
    groups: dict = {}
    for idx, (a, e) in enumerate(zip(actual, expected)):
        g = groups.setdefault(sk(e), {"a": [], "e": [], "last": idx})
        g["a"].append(a)
        g["e"].append(e)
        g["last"] = idx
    n = len(expected)
    for g in groups.values():
        boundary = g["last"] == n - 1
        if ties == "relax_boundary" and boundary:
            continue                      # 边界并列: 只要求排序键一致
        ka = sorted(str([norm(v, tol) for v in r]) for r in g["a"])
        ke = sorted(str([norm(v, tol) for v in r]) for r in g["e"])
        if ka != ke:
            return False, f"并列组内容不一致: {g['a']} vs {g['e']}"
    return True, ""
