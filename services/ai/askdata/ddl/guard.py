"""DDL 语句静态审查 (纵深防御)。

语句来源是本平台的确定性编译器, 这里的目的是: 即使上游 (IR/模板/未来自定义节点) 被污染,
也绝不把破坏性语句送进业务库。规则: 单语句、白名单前缀、禁写关键字 (跳过字符串字面量)。
"""
from __future__ import annotations

import re

ALLOWED = re.compile(r"^\s*(CREATE\s+(TABLE|UNIQUE\s+INDEX|INDEX|CONSTRAINT)|COMMENT\s+ON\s+(TABLE|COLUMN))\b", re.I)
FORBIDDEN = re.compile(r"\b(DROP|TRUNCATE|DELETE|UPDATE|INSERT|ALTER|GRANT|REVOKE|MERGE|LOAD|COPY|CALL|EXECUTE)\b", re.I)


class DdlViolation(Exception):
    def __init__(self, rule: str, message: str):
        super().__init__(message)
        self.rule, self.message = rule, message


def _strip_literals(sql: str) -> str:
    out, quote = [], None
    for ch in sql:
        if quote:
            if ch == quote:
                quote = None
            out.append(" ")
        elif ch in ("'", '"', "`"):
            quote = ch
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def check(statement: str) -> str:
    s = statement.strip()
    if not s:
        raise DdlViolation("ddl.empty", "空语句")
    bare = _strip_literals(s)
    if ";" in bare:
        raise DdlViolation("ddl.multi_statement", "不允许一次包含多条语句 (禁止用分号拼接)")
    if not ALLOWED.match(s):
        raise DdlViolation("ddl.not_allowed", f"不允许的语句类型: {s.split()[0] if s.split() else s}")
    m = FORBIDDEN.search(bare)
    if m:
        raise DdlViolation("ddl.forbidden_word", f"语句包含禁止的关键字: {m.group(1).upper()}")
    return s


def check_all(statements: list[str]) -> list[str]:
    if not statements:
        raise DdlViolation("ddl.empty", "没有可执行的语句")
    return [check(s) for s in statements]
