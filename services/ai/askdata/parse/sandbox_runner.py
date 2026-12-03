"""沙箱子进程 (由 sandbox.py 启动, 不在业务进程中执行任何模型生成的代码)。

协议: stdin 读 {"code": str, "text": str, "max_rows": int, "max_columns": int}
      stdout 写 {"ok": bool, "result": {...}, "logs": str} 或 {"ok": false, "error": str, "trace": str}
"""
from __future__ import annotations

import builtins
import contextlib
import io
import json
import os
import sys

SAFE_MODULES = {"re", "json", "datetime", "decimal", "math", "itertools", "functools",
                "collections", "csv", "io", "unicodedata", "string", "typing"}

_real_import = builtins.__import__


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level != 0 or name.split(".")[0] not in SAFE_MODULES:
        raise ImportError(f"沙箱不允许导入模块: {name}")
    return _real_import(name, globals, locals, fromlist, level)


def _safe_builtins() -> dict:
    b = dict(vars(builtins))
    for name in ("open", "exec", "eval", "compile", "input", "breakpoint", "exit", "quit",
                 "help", "globals", "locals", "vars", "getattr", "setattr", "delattr"):
        b.pop(name, None)
    b["__import__"] = _safe_import
    return b


def _limits() -> None:
    try:
        import resource
    except ImportError:
        return
    for name, value in (("RLIMIT_CPU", 10), ("RLIMIT_AS", 512 * 1024 * 1024),
                        ("RLIMIT_NOFILE", 64), ("RLIMIT_FSIZE", 0)):
        try:
            resource.setrlimit(getattr(resource, name), (value, value))
        except (ValueError, OSError):
            pass


def main() -> None:
    real_out = sys.stdout
    try:
        payload = json.load(sys.stdin.buffer)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"输入不合法: {e}"}), file=real_out)
        return
    code = payload.get("code") or ""
    text = payload.get("text") or ""
    max_rows = int(payload.get("max_rows") or 50000)
    max_columns = int(payload.get("max_columns") or 200)
    os.environ.clear()
    _limits()
    g = {"__builtins__": _safe_builtins(), "__name__": "__llm_parse__"}
    logs, out = io.StringIO(), {}
    try:
        with contextlib.redirect_stdout(logs), contextlib.redirect_stderr(logs):
            exec(compile(code, "<llm-parse>", "exec"), g)  # noqa: S102 沙箱内执行, AST 已审查
            fn = g.get("parse")
            if not callable(fn):
                raise RuntimeError("代码里没有定义 parse(text) 函数")
            result = fn(text)
        if not isinstance(result, dict):
            raise TypeError(f"parse(text) 必须返回对象, 实际是 {type(result).__name__}")
        columns, rows = result.get("columns"), result.get("rows")
        if not isinstance(columns, list) or not isinstance(rows, list):
            raise TypeError("返回值必须包含 columns 数组与 rows 数组")
        if not columns or len(columns) > max_columns:
            raise ValueError(f"列数须为 1 至 {max_columns}，实际 {len(columns)}")
        columns = [str(c) for c in columns]
        if any(not c.strip() for c in columns) or len(set(columns)) != len(columns):
            raise ValueError("字段名须非空且唯一")
        for i, row in enumerate(rows[:max_rows], 1):
            if not isinstance(row, (list, tuple)) or len(row) != len(columns):
                raise ValueError(f"第 {i} 条记录须有 {len(columns)} 列，请检查解析代码")
        truncated = len(rows) > max_rows or bool(result.get("truncated"))
        rows = rows[:max_rows]
        out = {"ok": True, "result": {"columns": columns, "rows": rows, "row_count": len(rows),
                                      "truncated": truncated},
               "logs": logs.getvalue()[:20000]}
    except BaseException as e:  # noqa: BLE001  生成代码的任何异常都要转成结构化错误
        out = {"ok": False, "error": f"{type(e).__name__}: {e}", "logs": logs.getvalue()[:20000]}
    print(json.dumps(out, ensure_ascii=False, default=str), file=real_out)


if __name__ == "__main__":
    main()
