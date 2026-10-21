"""资料解析与切分: PDF / Word (.docx) / Excel (.xlsx, .csv) / PowerPoint (.pptx) / 文本 (.txt, .md)
→ 带位置的片段 [{ordinal, content, metadata: {location, page|heading|sheet+rows|slide+title}}]。

切分原则:
  - 片段不跨越位置 (PDF 的页、Word/Markdown 的章节、Excel 的工作表、PPT 的幻灯片), 回答时能准确标出处;
  - 目标约 450 字, 单段超过 650 字时按句子切开; 小段落合并, 标题与正文落在同一片段里;
  - Excel/表格按行转成 “列名：值；…” 的文字, 每行自带列名, 检索时不依赖表头所在的片段。
不支持: 旧版 Office 格式 (.doc/.xls/.ppt, 请另存为新格式)、扫描件 PDF 的文字识别 (没有文字层时报错)。
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Callable, Optional

log = logging.getLogger("askdata.kb")

MAX_BYTES = 20 * 1024 * 1024
MAX_CHUNKS = 3000
MAX_ROWS = 20000
MAX_PAGES = 1000
TARGET = 450
MAX_LEN = 650

SUPPORTED = (".pdf", ".docx", ".xlsx", ".csv", ".pptx", ".txt", ".md")
LEGACY = {".doc": ".docx", ".xls": ".xlsx", ".ppt": ".pptx"}


class ParseError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class Block:
    text: str
    group: tuple                      # 同一 group 的块才会合并进同一片段
    loc: dict = field(default_factory=dict)
    row: Optional[int] = None         # Excel 行号 (合并时算行范围)
    heading: bool = False             # 标题本身: 只有标题的片段没有信息量 (标题已在位置里), 切分时丢弃


# ---------------------------------------------------------------------------- 文字清理
_WS = re.compile(r"[ \t　\xa0]+")
_ITEM = re.compile(r"^(\d{1,2}(\.\d{1,2})+\s|\d{1,2}[\.、)）]|[（(]\d{1,2}[)）]|[一二三四五六七八九十]{1,3}[、.．]|第[一二三四五六七八九十百\d]{1,4}[章节条部分]"
                   r"|[•·●▪■◆\-–*]\s?)")
_END = "。！？!?；;：:"
_CJK = re.compile(r"[㐀-鿿＀-￯　-〿]")


def clean(s: str) -> str:
    return _WS.sub(" ", (s or "").replace("\r", "")).strip()


def _joiner(a: str, b: str) -> str:
    """跨行拼接: 中文之间不加空格, 西文单词之间加空格。"""
    if not a or not b:
        return ""
    return "" if (_CJK.match(a[-1]) or _CJK.match(b[0])) else " "


def join_lines(lines: list[str]) -> list[str]:
    """PDF/纯文本的折行还原成段落: 上一行以句末标点结束、下一行是编号/条目、或遇到空行时分段;
    带编号的短行 (“第二章 住宿标准”“2.1 销售收入”, 多半是标题) 单独成段。"""
    paras: list[str] = []
    cur = ""
    for raw in lines:
        s = clean(raw)
        if not s:
            if cur:
                paras.append(cur)
                cur = ""
            continue
        if cur and (cur[-1] in _END or _ITEM.match(s) or (len(cur) <= 30 and _ITEM.match(cur) and cur[-1] not in "，,、")):
            paras.append(cur)
            cur = s
        else:
            cur = cur + _joiner(cur, s) + s if cur else s
    if cur:
        paras.append(cur)
    return paras


def fmt_value(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, dt.datetime):
        return v.date().isoformat() if (v.hour, v.minute, v.second) == (0, 0, 0) else v.isoformat(sep=" ", timespec="minutes")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return f"{v:.6g}"
    return clean(str(v))


def rows_to_lines(rows: list[list[str]]) -> tuple[Optional[list[str]], list[tuple[int, str]]]:
    """表格行 → 文字。首行像表头 (至少两个非空、不全是数字) 时, 数据行写成 “列名：值；…”; 否则用 “ | ” 连接。
    返回 (表头, [(行序号, 文字)]), 行序号从 0 开始 (含表头行)。"""
    rows = [[fmt_value(c) for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return None, []
    head = rows[0]
    named = [h for h in head if h]
    header = None
    if len(rows) > 1 and len(named) >= 2 and not all(re.fullmatch(r"[\d.,%\-]+", h) for h in named):
        header = head
    out: list[tuple[int, str]] = []
    for i, r in enumerate(rows):
        if header is not None and i == 0:
            continue
        if header is not None:
            parts = [f"{header[j] if j < len(header) and header[j] else f'第{j + 1}列'}：{v}" for j, v in enumerate(r) if v]
            text = "；".join(parts)
        else:
            dedup = [v for j, v in enumerate(r) if v and (j == 0 or v != r[j - 1])]
            text = " | ".join(dedup)
        if text:
            out.append((i, text))
    return header, out


# ---------------------------------------------------------------------------- 各格式
def _pdf(data: bytes) -> tuple[list[Block], dict]:
    import pdfplumber

    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001
        msg = str(e).lower()
        if "password" in msg or "encrypt" in msg:
            raise ParseError("kb.encrypted", "PDF 已加密, 请先解除密码保护再上传") from e
        raise ParseError("kb.corrupt", f"无法读取 PDF: {e}") from e
    with pdf:
        n = len(pdf.pages)
        if n > MAX_PAGES:
            raise ParseError("kb.too_large", f"PDF 共 {n} 页, 一份资料最多 {MAX_PAGES} 页")
        pages = []
        for p in pdf.pages:
            try:
                pages.append((p.extract_text() or "").split("\n"))
            except Exception as e:  # noqa: BLE001  个别页解析失败不影响其他页
                log.warning("PDF 第 %d 页解析失败: %s", p.page_number, e)
                pages.append([])
    # 页眉页脚: 在多数页上重复出现的行 (数字归一后比较), 以及单独的页码行
    norm = lambda s: re.sub(r"\d+", "#", clean(s))  # noqa: E731
    counts: dict[str, int] = {}
    for lines in pages:
        for s in {norm(x) for x in lines if clean(x)}:
            counts[s] = counts.get(s, 0) + 1
    repeated = {s for s, c in counts.items() if n >= 3 and c >= max(3, -(-n * 6 // 10)) and len(s) <= 60}
    pageno = re.compile(r"^[-—–\s]*(第\s*)?#\s*(页|/\s*#|页\s*/\s*共\s*#\s*页)?[-—–\s]*$")
    blocks: list[Block] = []
    for i, lines in enumerate(pages, start=1):
        kept = [x for x in lines if clean(x) and norm(x) not in repeated and not pageno.match(norm(x))]
        for para in join_lines(kept):
            blocks.append(Block(para, ("page", i), {"page": i, "location": f"第 {i} 页"}))
    return blocks, {"pages": n}


_HEADING_STYLE = re.compile(r"^(heading|标题)\s*(\d)$", re.I)


def _docx(data: bytes) -> tuple[list[Block], dict]:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        doc = Document(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001
        raise ParseError("kb.corrupt", f"无法读取 Word 文档: {e}") from e
    path: list[tuple[int, str]] = []
    blocks: list[Block] = []

    def loc() -> tuple[tuple, dict]:
        heading = " > ".join(t for _, t in path)
        return ("heading", heading), ({"heading": heading, "location": heading} if heading else {"location": ""})

    for child in doc.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, doc)
            text = clean(p.text)
            if not text:
                continue
            style = (p.style.name if p.style is not None else "") or ""
            m = _HEADING_STYLE.match(style.strip())
            level = int(m.group(2)) if m else (0 if style.strip().lower() in ("title", "标题") else None)
            if level is not None and len(text) <= 80:
                if level > 0:                      # 文档标题 (Title) 不进位置路径
                    path = [(lv, t) for lv, t in path if lv < level] + [(level, text)]
                g, lc = loc()
                blocks.append(Block(text, g, lc, heading=True))
            else:
                g, lc = loc()
                blocks.append(Block(text, g, lc))
        elif tag == "tbl":
            t = Table(child, doc)
            rows = []
            for r in t.rows:
                try:
                    rows.append([c.text for c in r.cells])
                except Exception:  # noqa: BLE001  不规则合并单元格
                    continue
            _, lines = rows_to_lines(rows)
            g, lc = loc()
            for _, line in lines:
                blocks.append(Block(line, g, lc))
    return blocks, {}


def _sheet_blocks(name: str, rows_iter, budget: list[int]) -> list[Block]:
    rows: list[list] = []
    numbers: list[int] = []
    for i, r in enumerate(rows_iter, start=1):
        if budget[0] <= 0:
            break
        if r is None or not any(v not in (None, "") for v in r):
            continue
        rows.append(list(r))
        numbers.append(i)
        budget[0] -= 1
    header, lines = rows_to_lines(rows)
    out = []
    for idx, text in lines:
        n = numbers[idx] if idx < len(numbers) else idx + 1
        out.append(Block(text, ("sheet", name), {"sheet": name}, row=n))
    return out


def _xlsx(data: bytes) -> tuple[list[Block], dict]:
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001
        raise ParseError("kb.corrupt", f"无法读取 Excel 文件: {e}") from e
    budget = [MAX_ROWS]
    blocks: list[Block] = []
    sheets = 0
    try:
        for ws in wb.worksheets:
            if getattr(ws, "sheet_state", "visible") != "visible":
                continue
            sheets += 1
            blocks += _sheet_blocks(ws.title, ws.iter_rows(values_only=True), budget)
    finally:
        wb.close()
    info = {"sheets": sheets}
    if budget[0] <= 0:
        info["warning"] = f"只读取了前 {MAX_ROWS} 行"
    return blocks, info


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _csv(data: bytes, name: str) -> tuple[list[Block], dict]:
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",\t;")
    except csv.Error:
        dialect = csv.excel
    budget = [MAX_ROWS]
    return _sheet_blocks(name, csv.reader(io.StringIO(text), dialect), budget), {"sheets": 1}


def _pptx(data: bytes) -> tuple[list[Block], dict]:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    try:
        prs = Presentation(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001
        raise ParseError("kb.corrupt", f"无法读取 PPT 文件: {e}") from e

    def shape_texts(shapes, title_id) -> list[str]:
        out: list[str] = []
        for sh in shapes:
            if sh.shape_id == title_id:
                continue
            if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                out += shape_texts(sh.shapes, title_id)
            elif getattr(sh, "has_table", False) and sh.has_table:
                _, lines = rows_to_lines([[c.text for c in r.cells] for r in sh.table.rows])
                out += [t for _, t in lines]
            elif getattr(sh, "has_text_frame", False) and sh.has_text_frame:
                out += [clean(p.text if hasattr(p, "text") else "".join(r.text for r in p.runs))
                        for p in sh.text_frame.paragraphs]
        return [t for t in out if t]

    blocks: list[Block] = []
    for i, slide in enumerate(prs.slides, start=1):
        title_shape = slide.shapes.title
        title = clean(title_shape.text) if title_shape is not None and title_shape.has_text_frame else ""
        loc = {"slide": i, "location": f"第 {i} 张幻灯片" + (f"「{title}」" if title else "")}
        if title:
            loc["title"] = title
        texts = ([title] if title else []) + shape_texts(slide.shapes, title_shape.shape_id if title_shape is not None else None)
        if slide.has_notes_slide:
            notes = clean(slide.notes_slide.notes_text_frame.text if slide.notes_slide.notes_text_frame else "")
            if notes:
                texts.append("备注：" + notes)
        for t in texts:
            blocks.append(Block(t, ("slide", i), loc))
    return blocks, {"slides": len(prs.slides)}


def _text(data: bytes, markdown: bool) -> tuple[list[Block], dict]:
    text = _decode(data)
    blocks: list[Block] = []
    path: list[tuple[int, str]] = []
    buf: list[str] = []

    def loc():
        heading = " > ".join(t for _, t in path)
        return ("heading", heading), ({"heading": heading, "location": heading} if heading else {"location": ""})

    def flush():
        g, lc = loc()
        for para in join_lines(buf):
            blocks.append(Block(para, g, lc))
        buf.clear()

    for line in text.split("\n"):
        m = re.match(r"^(#{1,6})\s+(.*)$", line) if markdown else None
        if m:
            flush()
            level = len(m.group(1))
            title = clean(m.group(2).strip("# "))
            path = [(lv, t) for lv, t in path if lv < level] + [(level, title)]
            g, lc = loc()
            blocks.append(Block(title, g, lc, heading=True))
        else:
            if markdown:
                line = re.sub(r"^\s*([-*+]|\d+\.)\s+", "· ", line)
                line = re.sub(r"(\*\*|__|`)", "", line)
                if re.match(r"^\s*\|?\s*:?-{3,}", line):
                    continue
                if line.strip().startswith("|"):
                    line = " | ".join(c.strip() for c in line.strip().strip("|").split("|"))
            buf.append(line)
    flush()
    return blocks, {}


# ---------------------------------------------------------------------------- 切分
_SENT = re.compile(r"(?<=[。！？!?；;\n])")


def split_long(text: str, target: int = TARGET, max_len: int = MAX_LEN) -> list[str]:
    """过长的段落按句子切开, 每段不超过 max_len; 没有句末标点的超长文字硬切。"""
    if len(text) <= max_len:
        return [text]
    out: list[str] = []
    cur = ""
    for s in _SENT.split(text):
        while len(s) > max_len:
            if cur:
                out.append(cur)
                cur = ""
            out.append(s[:target])
            s = s[target:]
        if cur and len(cur) + len(s) > target:
            out.append(cur)
            cur = s
        else:
            cur += s
    if cur.strip():
        out.append(cur)
    return [x.strip() for x in out if x.strip()]


def _rows_label(a: Optional[int], b: Optional[int]) -> str:
    if a is None:
        return ""
    return f"第 {a} 行" if a == b else f"第 {a}–{b} 行"


def chunk_blocks(blocks: list[Block], target: int = TARGET, max_len: int = MAX_LEN) -> list[dict]:
    chunks: list[dict] = []
    cur: list[str] = []
    cur_group: Optional[tuple] = None
    cur_loc: dict = {}
    rows: list[int] = []
    only_headings = True

    def flush():
        nonlocal cur, rows, only_headings
        if not cur:
            return
        meta = dict(cur_loc)
        if rows:
            meta["rows"] = [min(rows), max(rows)]
            meta["location"] = f"工作表“{meta.get('sheet', '')}” {_rows_label(min(rows), max(rows))}"
        content = "\n".join(cur)
        chunks.append({"content": content, "metadata": meta, "chars": len(content), "_heading_only": only_headings})
        cur, rows, only_headings = [], [], True

    for b in blocks:
        for piece in split_long(b.text, target, max_len):
            size = sum(len(x) + 1 for x in cur)
            if cur and (b.group != cur_group or size + len(piece) > target):
                flush()
            cur.append(piece)
            cur_group, cur_loc = b.group, b.loc
            only_headings = only_headings and b.heading
            if b.row is not None:
                rows.append(b.row)
    flush()
    kept = [c for c in chunks if not c["_heading_only"]] or chunks
    for i, c in enumerate(kept, start=1):
        c.pop("_heading_only")
        c["ordinal"] = i
    return kept


# ---------------------------------------------------------------------------- 入口
def extension(file_name: str) -> str:
    return os.path.splitext(file_name or "")[1].lower()


def parse(file_name: str, data: bytes) -> dict:
    """→ {chunks, chars, pages?/sheets?/slides?, warnings}; 不支持或解析失败时抛 ParseError。"""
    ext = extension(file_name)
    if ext in LEGACY:
        raise ParseError("kb.legacy_format", f"暂不支持旧版 Office 格式 ({ext}), 请另存为 {LEGACY[ext]} 后上传")
    if ext not in SUPPORTED:
        raise ParseError("kb.unsupported", f"不支持的文件类型: {ext or '无扩展名'} (支持 PDF、Word、Excel、PPT、TXT、Markdown、CSV)")
    if not data:
        raise ParseError("kb.empty", "文件是空的")
    if len(data) > MAX_BYTES:
        raise ParseError("kb.too_large", f"文件超过 {MAX_BYTES // 1024 // 1024} MB")
    parsers: dict[str, Callable[[], tuple[list[Block], dict]]] = {
        ".pdf": lambda: _pdf(data),
        ".docx": lambda: _docx(data),
        ".xlsx": lambda: _xlsx(data),
        ".csv": lambda: _csv(data, os.path.splitext(os.path.basename(file_name))[0]),
        ".pptx": lambda: _pptx(data),
        ".txt": lambda: _text(data, markdown=False),
        ".md": lambda: _text(data, markdown=True),
    }
    blocks, info = parsers[ext]()
    chunks = chunk_blocks(blocks)
    warnings = [info.pop("warning")] if info.get("warning") else []
    if not chunks:
        if ext == ".pdf":
            raise ParseError("kb.no_text", "PDF 里没有可提取的文字 (可能是扫描件或图片, 暂不支持文字识别)")
        raise ParseError("kb.no_text", "文件里没有可提取的文字")
    if len(chunks) > MAX_CHUNKS:
        warnings.append(f"内容过长, 只保留前 {MAX_CHUNKS} 个片段")
        chunks = chunks[:MAX_CHUNKS]
    return {"chunks": chunks, "chars": sum(c["chars"] for c in chunks), **info, "warnings": warnings}
