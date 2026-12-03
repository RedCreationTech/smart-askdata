"""Regression coverage for native table cells, ambiguous documents and Excel-style identifiers."""
import base64
import io
import json
from pathlib import Path

import pytest
from docx import Document

from askdata.app import ParseDetectRequest, ParseExportRequest, parse_detect, _full_parse
from askdata.ddl import ir
from askdata.parse.builtin import ParseError

FIXTURES = Path(__file__).resolve().parents[3] / "tools/field/fixtures/纸箱质检"


@pytest.mark.parametrize("ext", ["docx", "pdf"])
def test_real_table_preserves_blanks_and_full_export(ext):
    raw = (FIXTURES / f"纸板厚度抽检单.{ext}").read_bytes()
    data = dict(file_name=f"quality.{ext}", content_base64=base64.b64encode(raw).decode())
    expected = json.loads((FIXTURES / "逐格预期.json").read_text())
    preview = parse_detect(ParseDetectRequest(**data, limit=1))
    assert preview["detect"]["format"] == "document_table"
    assert preview["parse"]["rows"] == expected["rows"][:1]
    assert "复核说明" in preview["source"]["source_excerpt"]
    frame, _ = _full_parse(ParseExportRequest(**data, detected_format="document_table"))
    assert frame["rows"] == expected["rows"] and frame["columns"] == expected["columns"]


def test_incompatible_tables_require_custom_parser():
    doc = Document()
    for header in ("厚度", "湿度"):
        table = doc.add_table(rows=2, cols=2)
        for row, data in zip(table.rows, [["日期", header], ["2026-11-27", "0.95"]]):
            for cell, value in zip(row.cells, data):
                cell.text = value
    raw = io.BytesIO()
    doc.save(raw)
    data = dict(file_name="two.docx", content_base64=base64.b64encode(raw.getvalue()).decode())
    result = parse_detect(ParseDetectRequest(**data))
    assert result["requires_llm"] and result["source"]["table_warning"]
    with pytest.raises(ParseError, match="解析代码"):
        _full_parse(ParseExportRequest(**data))


def test_date_shaped_code_and_late_numeric_blank():
    spec = ir.from_sample(["批号", "厚度"], [["00010101", "1.05"]] * 220 + [["00010102", ""]], "qc")
    assert spec.columns[0].type == "varchar" and spec.columns[1].nullable
