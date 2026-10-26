"""确定性解析器 (指标 2-A1/A2/A3): CSV / JSON / JSONL / 日志 / Markdown 表格 / 键值对。

结构化数据不走大模型 — 规则解析的准确率与稳定性都更高; 只有自由文本/未知格式才交给 LLM 生成代码。
"""
from __future__ import annotations

import csv
import io
import json
import math
import re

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
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    rows = [r for r in rows if any((c or "").strip() for c in r)]
    if not rows:
        raise ParseError("parse.empty", "CSV 没有数据行")
    columns = _dedupe(rows[0])
    return _frame(columns, rows[1:], delimiter=delim)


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


def parse_json(text: str, meta: dict) -> dict:
    obj = json.loads(text)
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


def parse_jsonl(text: str, meta: dict) -> dict:
    records = [json.loads(ln.strip().rstrip(",")) for ln in text.splitlines() if ln.strip()]
    return _records_frame(records)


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


PARSERS = {"csv": parse_csv, "json": parse_json, "jsonl": parse_jsonl,
           "log": parse_log, "markdown": parse_markdown, "kv": parse_kv}


def parse(fmt: str, text: str, meta: dict | None = None) -> dict:
    fn = PARSERS.get(fmt)
    if fn is None:
        return {"columns": [], "rows": [], "row_count": 0, "truncated": False,
                "requires_llm": True, "note": "该格式没有预置解析器, 需要大模型生成解析代码"}
    out = fn(text, meta or {})
    out["format"] = fmt
    out["requires_llm"] = False
    return out
