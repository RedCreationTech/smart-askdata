"""LLM 生成解析代码并自动修正 (指标 2-B1 / 2-C1)。

流程: 给出样本片段与目标字段 → 模型输出 parse(text) 代码 → 沙箱在样本上试跑 →
失败把错误回灌给模型重写 (最多 max_attempts 次) → 成功返回代码、预览与尝试次数。
"""
from __future__ import annotations

from typing import Optional

from askdata.parse import sandbox

MAX_SAMPLE_CHARS = 8000

SYSTEM = """你是数据解析工程师, 负责把半结构化/自由文本解析成规整表格。
只输出一个 JSON 对象: {"code": "<python 代码>", "notes": "<一句话解析思路>"}。

代码要求:
- 必须定义 def parse(text): 返回 {"columns": [...], "rows": [[...]]};
- columns 用英文 snake_case, 数据行按 columns 顺序排列, 缺失值用 None;
- 只允许 re/json/datetime/decimal/math 等标准库; 不能读写文件、访问网络、执行系统命令、不能 print;
- 对脏数据容错: 空行、编码噪声、字段缺失、全角/半角标点、引号嵌套都不能抛异常;
- 不要访问代码里没有的数据, 不要编造数据行; 行数不超过 50000。"""


def build_prompt(text: str, instruction: Optional[str] = None, columns: Optional[list[str]] = None,
                 max_rows: int = 50000) -> str:
    lines = text.splitlines()
    parts = [f"文本片段 ({len(lines)} 行, 共 {len(text)} 字):",
             "-----",
             text[:MAX_SAMPLE_CHARS],
             "-----"]
    if instruction:
        parts.append("解析要求: " + instruction)
    if columns:
        parts.append("目标字段 (必须完全一致, 顺序一致): " + ", ".join(columns))
    parts.append(f"最多解析 {max_rows} 行。直接输出 JSON。")
    return "\n".join(parts)


def generate(llm, text: str, instruction: Optional[str] = None, columns: Optional[list[str]] = None,
             max_attempts: int = 3, timeout_ms: int = 8000, max_rows: int = 50000) -> dict:
    sample = (text or "")[:MAX_SAMPLE_CHARS]
    if not sample.strip():
        raise sandbox.SandboxError("parse.empty", "没有可解析的文本")
    base = build_prompt(sample, instruction, columns, max_rows)
    feedback, usages = None, []
    for attempt in range(1, max_attempts + 1):
        prompt = base if feedback is None else f"{base}\n\n上一次生成有问题: {feedback}\n请修正后重新输出完整 JSON。"
        try:
            obj, usage = llm.complete_json(SYSTEM, prompt)
            usages.append(usage)
        except Exception as e:  # noqa: BLE001  模型返回非法 JSON 也要触发重试
            feedback = f"输出不是合法 JSON ({type(e).__name__}: {e})"
            continue
        code = (obj or {}).get("code") or ""
        try:
            out = sandbox.run(code, sample, timeout_ms=timeout_ms, max_rows=max_rows)
            if out["row_count"] == 0:
                raise sandbox.SandboxError("parse.empty_result", "样本上解析出 0 行数据")
            if columns and [c.lower() for c in out["columns"]] != [c.lower() for c in columns]:
                raise sandbox.SandboxError(
                    "parse.columns_mismatch",
                    f"字段应为 {columns}, 实际是 {out['columns']}")
            return {"code": code, "notes": (obj or {}).get("notes"), "preview": out,
                    "attempts": attempt, "fixed": attempt > 1, "usage": usages, "model": llm.model}
        except sandbox.SandboxError as e:
            feedback = f"{e.message}" + (f"\n执行日志: {e.logs[-500:]}" if e.logs else "")
    raise sandbox.SandboxError("parse.codegen_failed", f"连续 {max_attempts} 次生成均不可用: {feedback}")
