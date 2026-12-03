"""确定性解析器 (指标 2-A1/A2/A3): CSV / JSON / JSONL / YAML / XML / 日志 / Markdown 表格 / 键值对。

结构化数据不走大模型 — 规则解析的准确率与稳定性都更高; 只有自由文本/未知格式才交给 LLM 生成代码。
YAML 与 JSON 共用同一套"对象 → 表"规则; XML 与 YAML 配置树共用"路径-值"兜底, 保证同类结构同类结果。
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import xml.etree.ElementTree as ElementTree

import yaml

from askdata.parse.detect import LOG_LINE

MAX_ROWS = 50000
MAX_COLUMNS = 200
MAX_CELL = 100000

KV_TOKEN = re.compile(r"""(\w[\w.\-]*)=(?:"([^"]*)"|'([^']*)'|(\S+))""")
MD_PIPE = re.compile(r"(?<!\\)\|")


class ParseError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _cell(v):
    if v is None or isinstance(v, (str, int, bool)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else str(v)
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def _frame(columns: list[str], rows: list[list], **extra) -> dict:
    if not columns:
        raise ParseError("parse.no_columns", "没有识别到字段")
    if len(columns) > MAX_COLUMNS:
        raise ParseError("parse.too_many_columns", f"字段超过 {MAX_COLUMNS} 个")
    truncated = len(rows) > MAX_ROWS
    rows = rows[:MAX_ROWS]
    width = len(columns)
    out = []
    for r in rows:
        r = [_cell(v) for v in list(r)[:width]]
        out.append(r + [None] * (width - len(r)))
    return {"columns": columns, "rows": out, "row_count": len(out), "truncated": truncated, **extra}


# ---------------------------------------------------------------- CSV
def _dedupe(names: list[str]) -> list[str]:
    seen, out = {}, []
    for i, raw in enumerate(names):
        name = (raw or "").strip() or f"col_{i + 1}"
        n = seen.get(name, 0) + 1
        seen[name] = n
        out.append(name if n == 1 else f"{name}_{n}")
    return out


def parse_csv(text: str, meta: dict) -> dict:
    delim = (meta or {}).get("delimiter") or ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delim, strict=True)
    columns, rows, issues = [], [], []
    issue_count = 0
    while True:
        line = reader.line_num + 1
        try:
            record = next(reader)
        except StopIteration:
            break
        except csv.Error as exc:
            raise ParseError("parse.csv_syntax", f"CSV 第 {line} 行起的记录格式有误（{exc}），请检查引号和分隔符") from None
        if not record or (len(record) == 1 and not record[0].strip() and len(columns) != 1):
            continue
        if not columns:
            columns = _dedupe(record)
        else:
            if len(record) != len(columns):
                issue_count += 1
                if len(issues) < 10:
                    issues.append({"line": line, "actual": len(record), "expected": len(columns)})
            if len(rows) <= MAX_ROWS:
                rows.append(record)
    if not columns:
        raise ParseError("parse.empty", "CSV 没有数据行")
    return _frame(columns, rows, delimiter=delim, width_error_count=issue_count, width_errors=issues)


# ---------------------------------------------------------------- JSON / JSONL
def _records_frame(records: list) -> dict:
    if not records:
        raise ParseError("parse.empty", "JSON 数组为空")
    if all(isinstance(r, dict) for r in records):
        columns: list[str] = []
        for r in records[:1000]:
            for k in r:
                if k not in columns:
                    columns.append(str(k))
        rows = [[r.get(c) for c in columns] for r in records]
        return _frame(columns, rows)
    rows = [r if isinstance(r, list) else [r] for r in records]
    width = max(len(r) for r in rows)
    return _frame([f"col_{i + 1}" for i in range(width)], rows)


def _object_frame(obj) -> dict:
    """对象 → 表: 数组按记录, 包装对象按其中的记录数组, 其余按列或单行。"""
    if isinstance(obj, list):
        return _records_frame(obj)
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
                f = _records_frame(v)
                return _frame(f["columns"], f["rows"], root=k)
        lists = [(k, v) for k, v in obj.items() if isinstance(v, list)]
        if lists:
            k, v = lists[0]
            return _frame([k], [[x] for x in v])
        return _frame(list(obj.keys()), [list(obj.values())])
    return _frame(["value"], [[obj]])


def parse_json(text: str, meta: dict) -> dict:
    return _object_frame(json.loads(text))


def parse_jsonl(text: str, meta: dict) -> dict:
    records = [json.loads(ln.strip().rstrip(",")) for ln in text.splitlines() if ln.strip()]
    return _records_frame(records)


# ---------------------------------------------------------------- YAML
def _frame_of(f: dict, **extra) -> dict:
    """把已有 frame 的附注 (如 root) 带过来, 再补新的说明字段。"""
    keep = {k: v for k, v in f.items() if k not in ("columns", "rows", "row_count", "truncated")}
    return _frame(f["columns"], f["rows"], **{**keep, **extra})


def _tree_rows(node, prefix: str = "", sep: str = ".", rows: list | None = None) -> list:
    """嵌套结构 → 路径/值 两列 (配置树兜底, 不丢字段)。"""
    rows = [] if rows is None else rows
    if isinstance(node, dict):
        if not node:
            rows.append([prefix, None])
        for k, v in node.items():
            _tree_rows(v, f"{prefix}{sep}{k}" if prefix else str(k), sep, rows)
    elif isinstance(node, list):
        if not node:
            rows.append([prefix, None])
        for i, v in enumerate(node):
            _tree_rows(v, f"{prefix}[{i}]", sep, rows)
    else:
        rows.append([prefix, _cell(node)])
    return rows


def _has_records(obj) -> bool:
    if isinstance(obj, list):
        return bool(obj)
    if isinstance(obj, dict):
        return any(isinstance(v, list) and v for v in obj.values())
    return True


def parse_yaml(text: str, meta: dict) -> dict:
    try:
        docs = [d for d in list(yaml.safe_load_all(text)) if d is not None]
    except yaml.YAMLError as e:
        raise ParseError("parse.yaml_invalid", f"YAML 语法错误: {str(e).splitlines()[0]}") from None
    if not docs:
        raise ParseError("parse.empty", "YAML 没有内容")
    if len(docs) > 1:
        if all(isinstance(d, dict) for d in docs):
            records = docs  # 每个文档一条记录
        elif all(isinstance(d, list) and d and all(isinstance(x, dict) for x in d) for d in docs):
            records = [x for d in docs for x in d]  # 每个文档是一批记录 → 汇总
        else:
            records = docs
        return _frame_of(_records_frame(records), documents=len(docs))
    doc = docs[0]
    if isinstance(doc, dict) and not _has_records(doc):
        return _frame(["path", "value"], _tree_rows(doc), shape="config_tree")
    return _frame_of(_object_frame(doc), documents=1)


# ---------------------------------------------------------------- XML
def _local(tag: str) -> str:
    """去掉命名空间, 列名只留元素名。"""
    return tag.split("}", 1)[-1]


def _xml_value(el) -> object:
    kids = list(el)
    if not kids:
        return (el.text or "").strip() or None
    out = {}
    for k, v in el.attrib.items():
        out[_local(k)] = v
    for ch in kids:
        name = _local(ch.tag)
        val = _xml_value(ch)
        if name in out:  # 同名子元素重复时汇成列表, 不覆盖
            prev = out[name]
            out[name] = (prev if isinstance(prev, list) else [prev]) + [val]
        else:
            out[name] = val
    return out


def _xml_record(el) -> dict:
    rec = {_local(k): v for k, v in el.attrib.items()}
    body = _xml_value(el)
    if isinstance(body, dict):
        for k, v in body.items():
            rec.setdefault(k, v)
    elif body is not None:
        rec["value"] = body
    return rec


def _xml_tree_rows(el, prefix: str = "", rows: list | None = None) -> list:
    rows = [] if rows is None else rows
    path = f"{prefix}/{_local(el.tag)}"
    for k, v in el.attrib.items():
        rows.append([f"{path}@{_local(k)}", v])
    kids = list(el)
    if not kids:
        rows.append([path, (el.text or "").strip() or None])
        return rows
    text = (el.text or "").strip()
    if text:
        rows.append([f"{path}#text", text])
    for ch in kids:
        _xml_tree_rows(ch, path, rows)
    return rows


def parse_xml(text: str, meta: dict) -> dict:
    s = text.strip()
    upper = s[:200000].upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise ParseError("parse.xml_unsafe", "为防实体膨胀与外部实体引用, 不解析含 DOCTYPE/ENTITY 声明的 XML")
    try:
        root = ElementTree.fromstring(s)
    except ElementTree.ParseError as e:
        raise ParseError("parse.xml_invalid", f"XML 结构不合法: {e}") from None
    groups: dict[str, list] = {}
    for ch in root:
        groups.setdefault(_local(ch.tag), []).append(ch)
    reps = [(t, els) for t, els in groups.items() if len(els) > 1]
    if reps:  # 重复的兄弟元素 = 记录行
        tag, els = max(reps, key=lambda kv: len(kv[1]))
        f = _records_frame([_xml_record(e) for e in els])
        return _frame_of(f, root=f"{_local(root.tag)}/{tag}", shape="records")
    return _frame(["path", "value"], _xml_tree_rows(root), root=_local(root.tag), shape="config_tree")


# ---------------------------------------------------------------- 日志
def parse_log(text: str, meta: dict) -> dict:
    records: list[dict] = []
    keys: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        rec: dict = {}
        rest = line
        m = LOG_LINE.match(line)
        if m:
            rec["timestamp"] = m.group("ts")
            rec["level"] = m.group("level").upper()
            rest = line[m.end():]
        for t in KV_TOKEN.finditer(rest):
            k = t.group(1)
            rec[k] = next((g for g in t.groups()[1:] if g is not None), "")
            if k not in keys:
                keys.append(k)
        msg = KV_TOKEN.sub("", rest).strip(" \t-|:[]")
        if msg:
            rec["message"] = msg
        records.append(rec)
    if not records:
        raise ParseError("parse.empty", "日志没有可解析的行")
    columns = [c for c in (["timestamp", "level"] + keys + ["message"]) if any(c in r for r in records)]
    return _frame(columns, [[r.get(c) for c in columns] for r in records])


# ---------------------------------------------------------------- Markdown 表格
def _md_cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip().replace("\\|", "|") for c in MD_PIPE.split(s)]


def parse_markdown(text: str, meta: dict) -> dict:
    lines = text.splitlines()
    for i in range(len(lines) - 1):
        if "|" in lines[i] and re.match(r"^\s*\|?\s*:?-{3,}", lines[i + 1]):
            header = _md_cells(lines[i])
            rows, j = [], i + 2
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                rows.append(_md_cells(lines[j]))
                j += 1
            return _frame(_dedupe(header), rows)
    raise ParseError("parse.no_table", "没有找到 Markdown 表格")


# ---------------------------------------------------------------- 键值对
def parse_kv(text: str, meta: dict) -> dict:
    rows = []
    for line in text.splitlines():
        s = line.strip().lstrip("-*• ").strip()
        if not s:
            continue
        m = re.match(r"^([^:=：]{1,60}?)\s*[:=：]\s*(.*)$", s)
        if m:
            rows.append([m.group(1).strip(), m.group(2).strip()])
    if not rows:
        raise ParseError("parse.no_fields", "没有识别到键值对")
    return _frame(["key", "value"], rows)


PARSERS = {"csv": parse_csv, "json": parse_json, "jsonl": parse_jsonl, "yaml": parse_yaml,
           "xml": parse_xml, "log": parse_log, "markdown": parse_markdown, "kv": parse_kv}


def parse(fmt: str, text: str, meta: dict | None = None) -> dict:
    fn = PARSERS.get(fmt)
    if fn is None:
        return {"columns": [], "rows": [], "row_count": 0, "truncated": False,
                "requires_llm": True, "note": "该格式没有预置解析器, 需要大模型生成解析代码"}
    out = fn(text, meta or {})
    out["format"] = fmt
    out["requires_llm"] = False
    return out
