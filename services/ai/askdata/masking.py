"""列级脱敏 (03 §6.1): Core 审批时按列级策略给出 approved.column_masks, AI Plane 在返回结果前把这些维度列脱敏。

脱敏在 AI Plane 执行后立即做, 原值不出 AI Plane: Core 存档、叙述、导出拿到的都是脱敏后的值。
规则: 11 位手机号保留前 3 后 4; 其余按长度保留首尾少量字符 (张伟 → 张*, 苏州高新社区卫生服务中心 → 苏州********中心)。
"""
from __future__ import annotations

import re
from typing import Any

_PHONE = re.compile(r"1\d{10}")


def mask_value(v: Any) -> Any:
    if v is None:
        return None
    s = str(v)
    n = len(s)
    if _PHONE.fullmatch(s):
        return s[:3] + "****" + s[-4:]
    if n <= 1:
        return "*"
    if n == 2:
        return s[0] + "*"
    if n <= 6:
        return s[0] + "*" * (n - 2) + s[-1]
    return s[:2] + "*" * (n - 4) + s[-2:]


def apply(result: dict, masks: list[dict]) -> dict:
    """就地脱敏 result 的 rows, 并在对应列上标记 masked: true。"""
    refs = {m.get("ref") for m in masks or [] if m.get("mode") == "mask"}
    cols = [i for i, c in enumerate(result.get("columns") or []) if c.get("ref") in refs]
    if not cols:
        return result
    for i in cols:
        result["columns"][i]["masked"] = True
    hit = set(cols)
    result["rows"] = [[mask_value(v) if i in hit else v for i, v in enumerate(row)] for row in result.get("rows") or []]
    return result
