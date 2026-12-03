"""请求输入归一化: 纯文本 或 base64 文件 (文本类直接解码, 文档类走 kb.parse 抽取)。"""
from __future__ import annotations

import base64
import os
from typing import Optional

MAX_BYTES = 20 * 1024 * 1024
TEXT_EXTS = (".csv", ".tsv", ".json", ".jsonl", ".log", ".txt", ".md", ".yaml", ".yml", ".xml", ".kv")


class InputError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def to_text(text: Optional[str] = None, file_name: Optional[str] = None,
            content_base64: Optional[str] = None) -> dict:
    if text is not None and str(text).strip():
        s = str(text).lstrip("\ufeff")
        return {"text": s, "source": "text", "file_name": None,
                "meta": {"chars": len(s), "encoding": "utf-8"}}
    if not content_base64:
        raise InputError("parse.input_required", "需要 text 或 content_base64 之一")
    try:
        data = base64.b64decode(content_base64, validate=False)
    except Exception:  # noqa: BLE001
        raise InputError("parse.invalid_base64", "content_base64 不是合法的 base64") from None
    if not data:
        raise InputError("parse.empty", "文件是空的")
    if len(data) > MAX_BYTES:
        raise InputError("parse.too_large", f"文件超过 {MAX_BYTES // 1024 // 1024} MB")
    name = file_name or "upload.txt"
    ext = os.path.splitext(name)[1].lower()
    if ext in TEXT_EXTS:
        from askdata.parse.detect import decode

        t, enc = decode(data)
        return {"text": t, "source": "file", "file_name": name,
                "meta": {"chars": len(t), "encoding": enc, "bytes": len(data), "source_excerpt": t[:4000]}}
    if ext in (".docx", ".pdf"):
        from askdata.parse.documents import extract

        return extract(name, data, ext)
    from askdata.kb import parse as kb_parse

    try:
        doc = kb_parse.parse(name, data)
    except kb_parse.ParseError as e:
        raise InputError(e.code, e.message) from None
    joined = "\n\n".join(c["content"] for c in doc["chunks"])
    meta = {k: v for k, v in doc.items() if k != "chunks"}
    meta.update({"chars": len(joined), "encoding": "utf-8", "chunks": len(doc["chunks"])})
    return {"text": joined, "source": "file", "file_name": name, "meta": meta}
