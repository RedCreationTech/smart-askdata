"""文本格式与编码识别 (指标 2-A1/2-B2)。

识别顺序按"确定性从强到弱": JSON → JSONL → XML → YAML → Markdown 表格 → 日志 → CSV → 键值对 → 自由文本。
返回的 encoding 会用于重新解码, 保证 GBK/UTF-8 混合、BOM、空行、嵌套引号都不会直接崩。
"""
from __future__ import annotations

import csv
import io
import json
import re
from typing import Optional
from xml.etree import ElementTree

FORMATS = ("csv", "json", "jsonl", "yaml", "xml", "log", "markdown", "kv", "text")
XML_VALIDATE_MAX = 2 * 1024 * 1024
YAML_VALIDATE_MAX = 4 * 1024 * 1024

LOG_LINE = re.compile(
    r"^\s*(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?|\d{2}:\d{2}:\d{2})"
    r"\s*[\[\(]?(?P<level>TRACE|DEBUG|INFO|WARN|WARNING|ERROR|FATAL|致命|错误|警告|信息)")
KV_LINE = re.compile(r"^\s*(?:[-*•]\s+)?[\w\u4e00-\u9fa5][\w\u4e00-\u9fa5 .\-/]{0,40}?\s*(?:(?<!\d)[:：]|=)\s*\S")
MD_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$")
XML_DECL = re.compile(r"<\?xml[^>]*\?>", re.I)
XML_ROOT = re.compile(r"<([A-Za-z_一-鿿][^\s>/]*)")
# YAML 只在出现"块结构"时才认领; 一行 key: value 仍交给键值对解析器, 两个口径不重叠。
YAML_DOC_MARK = re.compile(r"^(?:---|\.\.\.)[ \t]*(?:#.*)?$", re.M)
YAML_BLOCK_KEY = re.compile(r"^[ \t]*[\w一-鿿][^\s:#][^:#]*:[ \t]*(?:#.*)?$")
YAML_MAP_ITEM = re.compile(r"^[ \t]*-[ \t]+[\w一-鿿][^\s:#][^:#]*:[ \t]*(?:\S.*|(#.*))?$")
YAML_COMMENT = re.compile(r"^[ \t]*#")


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


def _try_xml(text: str) -> Optional[str]:
    """→ 根元素名; 不是合法 XML 时返回 None (不认领, 留给后续规则)。"""
    s = text.lstrip()
    if not s.startswith("<"):
        return None
    if "<!DOCTYPE" in s.upper() or "<!ENTITY" in s.upper():
        return None  # 含 DTD/实体声明: 既不认领也不让解析器执行
    decl = XML_DECL.match(s)
    if decl:
        s = s[decl.end():].lstrip()
    head = s[s.find("<"):] if "<" in s else ""
    m = XML_ROOT.match(head)
    if not m:
        return None
    if len(text) <= XML_VALIDATE_MAX:
        try:
            ElementTree.fromstring(s)
        except ElementTree.ParseError:
            return None
    return m.group(1)


def _yaml_blocky(text: str) -> bool:
    """有没有 YAML 特有的块结构 (文档标记 / 裸 key: / - key: 条目)。"""
    if YAML_DOC_MARK.search(text):
        return True
    for ln in text.splitlines():
        if not ln.strip() or YAML_COMMENT.match(ln):
            continue
        if YAML_BLOCK_KEY.match(ln) or YAML_MAP_ITEM.match(ln):
            return True
    return False


def _try_yaml(text: str) -> Optional[dict]:
    """→ {root, items}; 结构能被判成 YAML 记录/映射时才认领。"""
    if not _yaml_blocky(text):
        return None
    try:
        import yaml
    except ImportError:
        return None
    try:
        docs = [d for d in list(yaml.safe_load_all(text)) if d is not None]
    except Exception:  # noqa: BLE001 - 任何 YAML 语法错误都退回其它规则
        return None
    if not docs:
        return None
    head = docs[0]
    if isinstance(head, dict):
        return {"root": type(head).__name__, "documents": len(docs), "items": len(head)}
    if isinstance(head, list) and any(isinstance(x, dict) for x in head):
        return {"root": "list", "documents": len(docs), "items": len(head)}
    return None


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
    width = len(rows[0])
    if width < 2:
        return None
    consistent = sum(1 for r in rows[:50] if len(r) == width) / min(50, len(rows))
    return {"delimiter": delim, "width": width, "consistent": round(consistent, 3), "rows": len(rows)}


def _ratio(lines: list[str], rx: re.Pattern) -> float:
    return sum(1 for ln in lines if rx.match(ln)) / len(lines) if lines else 0.0


def detect(text: str, encoding: str = "utf-8", file_name: Optional[str] = None) -> dict:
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

    xml_root = _try_xml(text)
    if xml_root:
        return {"format": "xml", "confidence": 0.97, "encoding": encoding,
                "evidence": f"根元素 <{xml_root}>, 整体可被 XML 解析器接受", "meta": {"root": xml_root}}

    y = _try_yaml(text)
    if y:
        return {"format": "yaml", "confidence": 0.95 if y["documents"] == 1 else 0.93,
                "encoding": encoding,
                "evidence": f"块结构 + YAML 解析通过 (根 {y['root']}, {y['documents']} 个文档)",
                "meta": y}

    tables = _md_tables(text)
    if tables:
        return {"format": "markdown", "confidence": 0.93, "encoding": encoding,
                "evidence": f"检测到 {tables} 个 Markdown 表格", "meta": {"tables": tables}}

    log_ratio = _ratio(lines, LOG_LINE)
    if log_ratio >= 0.6 and len(lines) >= 2:
        return {"format": "log", "confidence": round(min(0.98, 0.6 + log_ratio * 0.35), 2), "encoding": encoding,
                "evidence": f"{log_ratio:.0%} 行带时间戳与日志级别", "meta": {"lines": len(lines)}}

    shape = _csv_shape(text)
    declared = (file_name or "").lower().endswith((".csv", ".tsv"))
    if declared and not shape:
        delimiter = "\t" if file_name.lower().endswith(".tsv") else ","
        try:
            delimiter = csv.Sniffer().sniff(lines[0], delimiters=",\t;|").delimiter
        except csv.Error:
            pass
        width = len(next(csv.reader([lines[0]], delimiter=delimiter)))
        shape = {"delimiter": delimiter, "width": width, "consistent": 0.0}
    if shape and (declared or shape["consistent"] >= 0.8):
        return {"format": "csv", "confidence": round(min(0.97, 0.6 + shape["consistent"] * 0.3), 2),
                "encoding": encoding, "evidence": f"分隔符 {shape['delimiter']!r}, {shape['width']} 列表头",
                "meta": shape}

    kv_ratio = _ratio(lines, KV_LINE)
    if kv_ratio >= 0.6:
        return {"format": "kv", "confidence": round(min(0.95, 0.55 + kv_ratio * 0.35), 2), "encoding": encoding,
                "evidence": f"{kv_ratio:.0%} 行是 key:value", "meta": {"lines": len(lines)}}

    # 半结构化: 有关系但确定性规则拿不准 → 交给大模型生成代码
    return {"format": "text", "confidence": 0.5, "encoding": encoding,
            "evidence": "没有命中确定性规则, 需要大模型按自然语言生成解析代码",
            "meta": {"lines": len(lines), "chars": len(text)}}
