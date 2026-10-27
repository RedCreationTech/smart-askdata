"""文本格式与编码识别 (指标 2-A1/2-B2)。

识别顺序按"确定性从强到弱": JSON → JSONL → Markdown 表格 → 日志 → CSV → 键值对 → 自由文本。
返回的 encoding 会用于重新解码, 保证 GBK/UTF-8 混合、BOM、空行、嵌套引号都不会直接崩。
"""
from __future__ import annotations

import csv
import io
import json
import re
from typing import Optional

FORMATS = ("csv", "json", "jsonl", "log", "markdown", "kv", "text")

LOG_LINE = re.compile(
    r"^\s*(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?|\d{2}:\d{2}:\d{2})"
    r"\s*[\[\(]?(?P<level>TRACE|DEBUG|INFO|WARN|WARNING|ERROR|FATAL|致命|错误|警告|信息)")
KV_LINE = re.compile(r"^\s*(?:[-*•]\s+)?[\w\u4e00-\u9fa5][\w\u4e00-\u9fa5 .\-/]{0,40}?\s*[:=：]\s*\S")
MD_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$")


class DetectError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def decode(data: bytes) -> tuple[str, str]:
    """按 BOM → UTF-8 → GB18030 依次尝试, 都失败时替换非法字节 (不崩)。"""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16"
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    for enc in ("utf-8", "gb18030"):
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace"), "utf-8-replace"


def _try_json(text: str):
    s = text.strip()
    if not s or s[0] not in "[{":
        return None
    try:
        return json.loads(s)
    except (json.JSONDecodeError, ValueError):
        return None


def _jsonl(text: str) -> list:
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip().rstrip(",")
        if not line:
            continue
        if not line.startswith("{"):
            return []
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            return []
    return out


def _md_tables(text: str) -> int:
    lines = text.splitlines()
    return sum(1 for a, b in zip(lines, lines[1:]) if "|" in a and MD_SEP.match(b))


def _csv_shape(text: str) -> Optional[dict]:
    sample = text[:65536]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        delim = dialect.delimiter
    except csv.Error:
        delim = None
        for cand in (",", "\t", ";", "|"):
            counts = [ln.count(cand) for ln in sample.splitlines() if ln.strip()][:50]
            if counts and min(counts) >= 1 and sum(1 for c in counts if c == max(set(counts), key=counts.count)) >= len(counts) * 0.8:
                delim = cand
                break
        if delim is None:
            return None
    try:
        rows = list(csv.reader(io.StringIO(sample), delimiter=delim))
    except csv.Error:
        return None
    rows = [r for r in rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        return None
    width = max(len(r) for r in rows[:50])
    if width < 2:
        return None
    consistent = sum(1 for r in rows[:50] if len(r) == width) / min(50, len(rows))
    return {"delimiter": delim, "width": width, "consistent": round(consistent, 3), "rows": len(rows)}


def _ratio(lines: list[str], rx: re.Pattern) -> float:
    return sum(1 for ln in lines if rx.match(ln)) / len(lines) if lines else 0.0


def detect(text: str, encoding: str = "utf-8") -> dict:
    """→ {format, confidence, encoding, evidence, meta}。"""
    if not text or not text.strip():
        raise DetectError("parse.empty", "没有可解析的文本")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    head = text.lstrip()

    obj = _try_json(text)
    if obj is not None:
        return {"format": "json", "confidence": 0.99, "encoding": encoding,
                "evidence": "整体可被 JSON 解析", "meta": {"root": type(obj).__name__}}

    jl = _jsonl(text)
    if len(jl) >= 2:
        return {"format": "jsonl", "confidence": 0.95, "encoding": encoding,
                "evidence": f"{len(jl)} 行均为 JSON 对象", "meta": {"lines": len(jl)}}

    tables = _md_tables(text)
    if tables:
        return {"format": "markdown", "confidence": 0.93, "encoding": encoding,
                "evidence": f"检测到 {tables} 个 Markdown 表格", "meta": {"tables": tables}}

    log_ratio = _ratio(lines, LOG_LINE)
    if log_ratio >= 0.6 and len(lines) >= 2:
        return {"format": "log", "confidence": round(min(0.98, 0.6 + log_ratio * 0.35), 2), "encoding": encoding,
                "evidence": f"{log_ratio:.0%} 行带时间戳与日志级别", "meta": {"lines": len(lines)}}

    shape = _csv_shape(text)
    if shape and shape["consistent"] >= 0.8:
        return {"format": "csv", "confidence": round(min(0.97, 0.6 + shape["consistent"] * 0.3), 2),
                "encoding": encoding, "evidence": f"分隔符 {shape['delimiter']!r}, {shape['width']} 列且列数一致",
                "meta": shape}

    kv_ratio = _ratio(lines, KV_LINE)
    if kv_ratio >= 0.6:
        return {"format": "kv", "confidence": round(min(0.95, 0.55 + kv_ratio * 0.35), 2), "encoding": encoding,
                "evidence": f"{kv_ratio:.0%} 行是 key:value", "meta": {"lines": len(lines)}}

    # 半结构化: 有关系但确定性规则拿不准 → 交给大模型生成代码
    return {"format": "text", "confidence": 0.5, "encoding": encoding,
            "evidence": "没有命中确定性规则, 需要大模型按自然语言生成解析代码",
            "meta": {"lines": len(lines), "chars": len(text)}}
