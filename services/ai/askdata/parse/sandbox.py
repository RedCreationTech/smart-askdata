"""解析代码沙箱 (指标 2-B1): 静态审查 + 独立子进程 + 资源限制 + 超时 + 输出校验。

三层防护:
  1. AST 审查: 只允许白名单模块, 禁文件/网络/进程/反射类调用与双下划线属性;
  2. 子进程: `python -I -S -B` 隔离环境, 清空环境变量, RLIMIT_CPU/AS/NOFILE/FSIZE;
  3. 结果校验: 行列数上限、单元格类型收敛、输出体积上限。

说明: 进程隔离 + 资源限制不构成容器级隔离; 生产部署应把 AI Plane 放进受限容器 (只读根盘、无出网)。
"""
from __future__ import annotations

import ast
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RUNNER = Path(__file__).with_name("sandbox_runner.py")
MAX_CODE = 100_000
MAX_TEXT = 2_000_000
MAX_OUTPUT = 32 * 1024 * 1024
SAFE_MODULES = {"re", "json", "datetime", "decimal", "math", "itertools", "functools",
                "collections", "csv", "io", "unicodedata", "string", "typing"}
DENY_NAMES = {"exec", "eval", "compile", "open", "input", "__import__", "globals", "locals",
              "vars", "getattr", "setattr", "delattr", "breakpoint", "exit", "quit",
              "memoryview", "object", "super", "type"}


class SandboxError(Exception):
    def __init__(self, code: str, message: str, logs: str = ""):
        super().__init__(message)
        self.code, self.message, self.logs = code, message, logs


def check_code(code: str) -> ast.Module:
    if not isinstance(code, str) or not code.strip():
        raise SandboxError("parse.empty_code", "解析代码为空")
    if len(code) > MAX_CODE:
        raise SandboxError("parse.code_too_large", f"解析代码超过 {MAX_CODE} 字符")
    try:
        tree = ast.parse(code, "<llm-parse>")
    except SyntaxError as e:
        raise SandboxError("parse.syntax_error", f"第 {e.lineno} 行语法错误: {e.msg}") from None
    if not any(isinstance(n, ast.FunctionDef) and n.name == "parse" for n in tree.body):
        raise SandboxError("parse.no_entry", "代码里必须定义 def parse(text) 函数")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] not in SAFE_MODULES:
                    raise SandboxError("parse.import_forbidden", f"不允许导入模块: {a.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level or (node.module or "").split(".")[0] not in SAFE_MODULES:
                raise SandboxError("parse.import_forbidden", f"不允许导入模块: {node.module}")
        elif isinstance(node, ast.Name) and node.id in DENY_NAMES:
            raise SandboxError("parse.call_forbidden", f"不允许使用: {node.id}")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise SandboxError("parse.attr_forbidden", f"不允许访问私有属性: {node.attr}")
    return tree


def _plain(v):
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else str(v)
    return json.dumps(v, ensure_ascii=False)


def run(code: str, text: str, timeout_ms: int = 8000, max_rows: int = 50000, max_columns: int = 200) -> dict:
    check_code(code)
    text = text or ""
    truncated_input = len(text) > MAX_TEXT
    payload = json.dumps({"code": code, "text": text[:MAX_TEXT], "max_rows": max_rows,
                          "max_columns": max_columns}, ensure_ascii=False).encode("utf-8")
    cwd = tempfile.mkdtemp(prefix="askdata-parse-")
    t0 = time.monotonic()
    try:
        proc = subprocess.run(  # noqa: S603 固定解释器与脚本路径, 无 shell
            [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(RUNNER)],
            input=payload, capture_output=True, timeout=max(1, timeout_ms) / 1000,
            cwd=cwd, start_new_session=(os.name != "nt"),
            env={"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
    except subprocess.TimeoutExpired:
        raise SandboxError("parse.timeout", f"解析代码执行超过 {timeout_ms} 毫秒, 已终止") from None
    finally:
        shutil.rmtree(cwd, ignore_errors=True)
    elapsed = int((time.monotonic() - t0) * 1000)
    if len(proc.stdout) > MAX_OUTPUT:
        raise SandboxError("parse.output_too_large", "解析结果超过 32 MB")
    try:
        out = json.loads(proc.stdout.decode("utf-8", "replace") or "{}")
    except json.JSONDecodeError:
        tail = (proc.stderr or b"").decode("utf-8", "replace")[-1000:]
        raise SandboxError("parse.sandbox_error", f"沙箱没有返回结果: {tail or '子进程异常退出'}") from None
    if not out.get("ok"):
        raise SandboxError("parse.runtime_error", out.get("error") or "解析代码执行失败", out.get("logs", ""))
    result = out["result"]
    rows = [[_plain(c) for c in r] for r in result.get("rows", [])][:max_rows]
    return {"columns": result.get("columns", []), "rows": rows, "row_count": len(rows),
            "truncated": bool(result.get("truncated")) or truncated_input or len(result.get("rows", [])) > len(rows),
            "elapsed_ms": elapsed, "logs": out.get("logs", "")}
