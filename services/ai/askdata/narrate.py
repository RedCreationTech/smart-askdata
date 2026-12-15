"""叙述与图表建议 (03 §8)。默认用确定性模板; 配置大模型时可生成更自然的结论, 但必须通过数字核对。"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Optional

from askdata.semantic.model import SemanticModel

# ------------------------------------------------------------------ 格式化

def fmt_value(v: Any, fmt: Optional[dict]) -> str:
    if v is None:
        return "—"
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return str(v)
    fmt = fmt or {}
    unit = fmt.get("unit", "")
    if unit == "%":
        return f"{v * 100:.{fmt.get('decimals', 1)}f}%"
    if unit == "元":
        a = abs(v)
        if a >= 1e8:
            return f"{v / 1e8:.2f} 亿元"
        if a >= 1e4:
            return f"{v / 1e4:.1f} 万元"
        return f"{v:,.2f} 元"
    dec = fmt.get("decimals", 0 if float(v).is_integer() else 2)
    s = f"{v:,.{dec}f}"
    return f"{s} {unit}".strip() if unit else s


def fmt_pct_change(v: Optional[float]) -> str:
    if v is None:
        return "无可比数据"
    arrow = "↑" if v > 0 else ("↓" if v < 0 else "持平")
    return f"{arrow}{abs(v) * 100:.1f}%" if v != 0 else "持平"


def window_label(win: Optional[list[str]]) -> str:
    if not win:
        return ""
    s, e = dt.date.fromisoformat(win[0]), dt.date.fromisoformat(win[1])
    last = e - dt.timedelta(days=1)
    if s.day == 1 and e.day == 1:
        months = (e.year - s.year) * 12 + e.month - s.month
        if months == 1:
            return f"{s.year}年{s.month}月"
        if months == 3 and s.month in (1, 4, 7, 10):
            return f"{s.year}年Q{(s.month - 1) // 3 + 1}"
        if months == 12 and s.month == 1:
            return f"{s.year}年"
        return f"{s.year}年{s.month}月–{last.year}年{last.month}月" if s.year != last.year else f"{s.year}年{s.month}–{last.month}月"
    if s.year == last.year:
        return f"{s.year}年{s.month}月{s.day}日–{last.month}月{last.day}日"
    return f"{s.isoformat()} – {last.isoformat()}"


# ------------------------------------------------------------------ 图表

def chart_spec(plan: dict, result: dict) -> dict:
    cols = result["columns"]
    rows = result["rows"]
    kinds = [c["kind"] for c in cols]
    dims = [c for c in cols if c["kind"] == "dimension"]
    metrics = [c for c in cols if c["kind"] == "metric"]
    time_col = next((c for c in cols if c["kind"] == "time"), None)
    share = next((c for c in cols if c.get("compare") == "share"), None)
    if plan.get("intent") == "detail_query" or not metrics:
        return {"chart_type": "table"}
    if len(rows) == 1 and not time_col and (not dims or plan.get("limit") == 1):
        return {"chart_type": "kpi", "encoding": {"value": metrics[0]["name"],
                                                   "values": [m["name"] for m in metrics],
                                                   "delta": next((c["name"] for c in cols if (c.get("compare") or "").endswith("_pct")), None)}}
    if time_col:
        return {"chart_type": "line", "encoding": {"x": time_col["name"], "y": [m["name"] for m in metrics],
                                                    "series": dims[0]["name"] if dims else None}}
    if share and len(dims) == 1 and len(rows) <= 6:
        return {"chart_type": "pie", "encoding": {"category": dims[0]["name"], "value": metrics[0]["name"]}}
    if len(dims) == 1 and len(rows) <= 30:
        prev = next((c["name"] for c in cols if c.get("compare") == "prev"), None)
        long_labels = any(len(str(r[cols.index(dims[0])])) > 6 for r in rows)
        ys = [m["name"] for m in metrics] + ([prev] if prev else [])
        return {"chart_type": "bar", "encoding": {"x": dims[0]["name"], "y": ys, "horizontal": long_labels}}
    if len(dims) == 2:
        order = (plan.get("order_by") or [{}])[0]
        y = next((m["name"] for m in metrics if m["ref"] == order.get("ref")), metrics[0]["name"])
        return {"chart_type": "grouped_bar", "encoding": {"x": dims[0]["name"], "series": dims[1]["name"], "y": [y]}}
    return {"chart_type": "table"}


# ------------------------------------------------------------------ 模板叙述

def narrate(model: SemanticModel, plan: dict, result: dict) -> dict:
    cols, rows = result["columns"], result["rows"]
    idx = {c["name"]: i for i, c in enumerate(cols)}
    win = (result.get("windows") or {}).get("cur")
    when = window_label(win)
    def shown(f):                                # 有 value_labels 的维度显示业务说法 (rejected → 拒收)
        labels = (model.dimensions.get(f.get("ref"), {}) or {}).get("value_labels") or {}
        return "、".join(labels.get(str(v), str(v)) for v in f["values"])

    filters = "".join(shown(f) for f in plan.get("filters", []) if f["op"] in ("in", "="))
    prefix = f"{when}{filters}"
    notes: list[str] = []
    highlights: list[dict] = []

    if plan.get("intent") == "detail_query":
        ent = model.label(plan["detail"]["entity"])
        head = f"{prefix}的{ent}共 {result['row_count']} 条" if prefix else f"共找到 {result['row_count']} 条{ent}记录"
        text = head + ("（仅显示前部分）" if result.get("truncated") else "") + "。"
        return {"text": text, "highlights": [{"label": "记录数", "value": str(result["row_count"])}],
                "followups": [], "chart": chart_spec(plan, result)}

    if not rows:
        return {"text": f"{prefix}没有查到数据。可能原因：该时间范围内没有业务发生、过滤条件过严，或超出了你的数据权限范围。",
                "highlights": [], "followups": ["换一个时间范围", "去掉过滤条件"], "chart": {"chart_type": "table"}}

    metric_cols = [c for c in cols if c["kind"] == "metric"]
    dim_cols = [c for c in cols if c["kind"] == "dimension"]
    time_col = next((c for c in cols if c["kind"] == "time"), None)
    m0 = metric_cols[0]
    pct = next((c for c in cols if (c.get("compare") or "").endswith("_pct")), None)
    share = next((c for c in cols if c.get("compare") == "share"), None)
    val = lambda r, c: r[idx[c["name"]]]  # noqa: E731
    cmp_word = {"yoy_pct": "同比", "mom_pct": "环比", "pop_pct": "较上期"}.get(pct["compare"]) if pct else None

    if not dim_cols and not time_col:
        r = rows[0]
        parts = [f"{m['label']}为 {fmt_value(val(r, m), m.get('format'))}" for m in metric_cols]
        text = f"{prefix}" + "，".join(parts)
        if pct:
            text += f"，{cmp_word} {fmt_pct_change(val(r, pct))}"
        text += "。"
        highlights = [{"label": m["label"], "value": fmt_value(val(r, m), m.get("format")),
                       "delta": fmt_pct_change(val(r, pct)) if pct else None} for m in metric_cols]
    elif time_col and not dim_cols:
        series = [(val(r, time_col), val(r, m0)) for r in rows if val(r, m0) is not None]
        hi = max(series, key=lambda x: x[1])
        lo = min(series, key=lambda x: x[1])
        text = (f"{prefix}{m0['label']}共 {len(series)} 个时间点，最高为 {hi[0]}（{fmt_value(hi[1], m0.get('format'))}），"
                f"最低为 {lo[0]}（{fmt_value(lo[1], m0.get('format'))}）。")
        if win and dt.date.fromisoformat(win[1]) > dt.date.today():
            notes.append("最后一个时间点为未完结周期，数值偏小属正常。")
        highlights = [{"label": "最高", "value": f"{hi[0]} {fmt_value(hi[1], m0.get('format'))}"},
                      {"label": "最低", "value": f"{lo[0]} {fmt_value(lo[1], m0.get('format'))}"}]
    elif time_col and dim_cols:
        d0 = dim_cols[0]
        valid = [r for r in rows if isinstance(val(r, m0), (int, float)) and not isinstance(val(r, m0), bool)]
        if not valid:
            text = f"{prefix}查询到 {len(rows)} 行，但{m0['label']}均缺少可比数据。"
        else:
            grain = (plan.get("time") or {}).get("grain")
            period = lambda t: str(t)[:4] if grain == "year" else (str(t)[:7] if grain == "month" else str(t)[:10])  # noqa: E731
            hi = max(valid, key=lambda r: val(r, m0))
            points = sorted({val(r, time_col) for r in valid})
            last_t = points[-1]
            last_top = max((r for r in valid if val(r, time_col) == last_t), key=lambda r: val(r, m0))
            text = (f"{prefix}{d0['label']}单期{m0['label']}最高为 {period(val(hi, time_col))} 的{val(hi, d0)}"
                    f"（{fmt_value(val(hi, m0), m0.get('format'))}）")
            if last_t != val(hi, time_col):
                text += (f"；最近一期（{period(last_t)}）最高为 {val(last_top, d0)}"
                         f"（{fmt_value(val(last_top, m0), m0.get('format'))}）")
            text += "。"
            highlights = [{"label": "单期最高", "value": f"{period(val(hi, time_col))} {val(hi, d0)} {fmt_value(val(hi, m0), m0.get('format'))}"}]
    else:
        d0 = dim_cols[0]
        order = (plan.get("order_by") or [{}])[0]
        sort_m = next((m for m in metric_cols if m["ref"] == order.get("ref")), m0)
        ranked = [r for r in rows if val(r, sort_m) is not None]
        asc = order.get("dir") == "asc"
        top = ranked[:3]
        word = "最低" if asc else "最高"
        d1 = dim_cols[1] if len(dim_cols) > 1 else None
        ordered_ms = [sort_m] + [m for m in metric_cols if m is not sort_m]

        def metric_part(r, m, first=False):
            s = fmt_value(val(r, m), m.get("format")) if (first and m is m0) else f"{m['label']} {fmt_value(val(r, m), m.get('format'))}"
            if m is m0:
                s += (f"，{cmp_word}{fmt_pct_change(val(r, pct))}" if pct else "")
                s += (f"，占 {val(r, share) * 100:.1f}%" if share and val(r, share) is not None else "")
            return s

        def row_label(r):
            name = f"{val(r, d0)}·{val(r, d1)}" if d1 else str(val(r, d0))
            return f"{name}（" + "，".join(metric_part(r, m, i == 0) for i, m in enumerate(ordered_ms)) + "）"

        items = "、".join(row_label(r) for r in top)
        if len(ranked) == 1:
            if plan.get("limit") == 1:
                text = (f"{prefix}{sort_m['label']}{word}的{d0['label']}是{val(top[0], d0)}，"
                        f"{sort_m['label']}为 {fmt_value(val(top[0], sort_m), sort_m.get('format'))}")
            else:
                text = f"{prefix}{items.replace('（', '的' + m0['label'] + '为 ', 1).rstrip('）')}"
        else:
            dim_phrase = f"{d0['label']}和{d1['label']}" if d1 else d0["label"]
            text = f"{prefix}{sort_m['label']}{word}的{dim_phrase}依次是：{items}"
        sum_m = next((m for m in (m0, sort_m)
                      if m.get("format", {}).get("unit") != "%"
                      and model.metrics[m["ref"]].get("additivity", "additive") == "additive"), None)
        if sum_m and len(ranked) > 1:
            total = sum(val(r, sum_m) for r in ranked if val(r, sum_m) is not None)
            text += f"；合计{sum_m['label']} {fmt_value(total, sum_m.get('format'))}"
            if pct and sum_m is m0:
                prev_col = next(c for c in cols if c.get("compare") == "prev" and c["ref"] == m0["ref"])
                prev_total = sum(val(r, prev_col) or 0 for r in rows)
                if prev_total:
                    text += f"，{cmp_word} {fmt_pct_change((total - prev_total) / prev_total)}"
                growth = max((r for r in rows if val(r, pct) is not None), key=lambda r: val(r, pct), default=None)
                if growth is not None and growth is not top[0]:
                    text += f"；增速最快的是{val(growth, d0)}（{fmt_pct_change(val(growth, pct))}）"
            highlights.append({"label": f"合计{sum_m['label']}", "value": fmt_value(total, sum_m.get("format"))})
        text += "。"
        highlights.insert(0, {"label": f"{word}", "value": f"{val(top[0], d0)} {fmt_value(val(top[0], sort_m), sort_m.get('format'))}"})

    for w in result.get("warnings", []):
        if w.startswith("outlier:"):
            notes.append("部分比率异常偏高，通常是同期分母（如销售额）很小导致，请结合绝对值判断。")
        elif w.startswith("null_ratio:"):
            notes.append("较多行缺少可比数据（显示为 —）。")
    if result.get("truncated") and result["row_count"] > 1:
        notes.append(f"结果较多，仅显示前 {result['row_count']} 行。")
    if notes:
        text += "\n" + " ".join(dict.fromkeys(notes))
    return {"text": text, "highlights": highlights, "followups": followups(model, plan, rows, dim_cols, idx),
            "chart": chart_spec(plan, result)}


def followups(model: SemanticModel, plan: dict, rows, dim_cols, idx) -> list[str]:
    out = []
    metric = model.label(plan["metrics"][0]["ref"]) if plan.get("metrics") else ""
    if not plan.get("compare"):
        out.append(f"{metric}同比怎么样")
    if not dim_cols:
        for cand in ("dim.region", "dim.product_category", "dim.line_name"):
            if plan.get("metrics") and cand in model.dimensions and model.dimension_allowed(plan["metrics"][0]["ref"], cand):
                out.append(f"按{model.label(cand)}拆分")
                break
    elif rows and not dim_cols[0].get("masked"):
        # 脱敏的列不给 “某某的趋势” 这类追问: 追问会按脱敏值筛选, 既查不到也不被允许
        out.append(f"{rows[0][idx[dim_cols[0]['name']]]}的{metric}趋势")
    if not (plan.get("time") or {}).get("grain"):
        out.append(f"近 12 个月{metric}趋势")
    return out[:3]


# ------------------------------------------------------------------ 数字核对

_NUM = re.compile(r"(?<![\w.])(-?\d[\d,]*(?:\.\d+)?)\s*(亿|万)?\s*(%)?")


def _derived_values(result: dict) -> list[float]:
    vals: list[float] = []
    cols = list(zip(*result["rows"])) if result["rows"] else []
    sums = []
    for col in cols:
        nums = [float(v) for v in col if isinstance(v, (int, float)) and not isinstance(v, bool)]
        vals += nums
        if nums:
            sums.append(sum(nums))
    vals += sums
    for a in sums:                      # 合计之间的相对变化 (合计同比)
        for b in sums:
            if b:
                vals.append((a - b) / b)
    return vals


def numbers_supported(text: str, result: dict) -> bool:
    """叙述中每个数字都必须能由结果集的值、列合计或合计间变化率按显示精度得到 (日期/名次等 ≤31 的裸整数除外)。"""
    values = _derived_values(result)
    for m in _NUM.finditer(text):
        raw, unit, pct = m.group(1).replace(",", ""), m.group(2), m.group(3)
        n = float(raw)
        if not unit and not pct and "." not in raw and abs(n) <= 31:
            continue
        if not unit and not pct and "." not in raw and 1900 <= n <= 2100:
            continue                    # 年份
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        scale = {"亿": 1e8, "万": 1e4}.get(unit or "", 1) / (100 if pct else 1)
        target, tol = n * scale, 0.5 * 10 ** -decimals * scale * 1.01
        if not any(abs(abs(v) - abs(target)) <= tol for v in values):
            return False
    return True
