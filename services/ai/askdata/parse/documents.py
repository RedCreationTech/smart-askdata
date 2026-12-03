"""Extract document text for custom parsers and preserve unambiguous native table cells."""
import io
import re

from askdata.kb.parse import MAX_PAGES
from askdata.parse.builtin import _frame
from askdata.parse.files import InputError


def _word(data):
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(io.BytesIO(data))
    text, tables = [], []
    for block in doc.iter_inner_content():
        if isinstance(block, Paragraph):
            text.append(block.text)
        elif isinstance(block, Table):
            rows = [[cell.text.strip() for cell in row.cells] for row in block.rows]
            location = f"表 {len(tables) + 1}"
            text.extend("\t".join(row) for row in rows)
            irregular = bool(block._tbl.xpath(".//w:gridSpan|.//w:vMerge|.//w:gridBefore|.//w:gridAfter|.//w:tc/w:tbl"))
            tables.append((location, rows, irregular))
    return "\n".join(text), tables, {}


def _pdf(data):
    import pdfplumber

    text, tables, empty_pages = [], [], []
    with pdfplumber.open(io.BytesIO(data)) as doc:
        if len(doc.pages) > MAX_PAGES:
            raise InputError("kb.too_large", f"PDF 超过 {MAX_PAGES} 页")
        for page in doc.pages:
            raw = page.extract_text() or ""
            text.append(raw)
            if not raw.strip():
                empty_pages.append(page.page_number)
            for i, rows in enumerate(page.extract_tables(), 1):
                irregular = any(cell is None for row in rows for cell in row)
                tables.append((f"第 {page.page_number} 页表 {i}", rows, irregular))
            page.close()
        meta = {"pages": len(doc.pages), "empty_pages": empty_pages}
    return "\n\n".join(text), tables, meta


def extract(name, data, ext):
    try:
        text, tables, meta = (_word if ext == ".docx" else _pdf)(data)
    except InputError:
        raise
    except Exception as exc:
        code = "kb.encrypted" if "password" in type(exc).__name__.lower() else "kb.corrupt"
        raise InputError(code, "文件已加密，请先解密" if code == "kb.encrypted" else "无法读取文档，请检查文件格式和完整性") from exc
    if not text.strip():
        raise InputError("kb.no_text", "文档没有可提取的文字，扫描件需先做文字识别")
    meta.update(chars=len(text), bytes=len(data), encoding="utf-8", source_excerpt=text[:4000],
                table_count=len(tables))
    src = {"text": text, "file_name": name, "source": "file", "meta": meta}
    if not tables:
        return src
    header, records = None, []
    for location, grid, irregular in tables:
        cells = [[(v or "").strip() for v in row] for row in grid]
        cols = cells[0] if cells else []
        if (irregular or len(cols) < 2 or not all(cols) or len(set(cols)) != len(cols)
                or not any(re.search(r"[^\d.\s+-]", c) for c in cols)
                or len(cells) < 2 or any(len(row) != len(cols) for row in cells)
                or (header and cols != header) or meta.get("empty_pages")):
            meta["table_warning"] = "表头、单元格结构或文字层不完整，请核对原文并指定解析规则"
            return src
        header = cols
        records.extend([v if v else None for v in row] for row in cells[1:] if any(row))
    meta["table_locations"] = [location for location, _, _ in tables]
    src["document_table"] = _frame(header, records)
    return src
