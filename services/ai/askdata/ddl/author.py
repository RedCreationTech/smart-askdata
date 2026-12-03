"""LLM 建表意图生成: 自然语言描述 / 数据样本 → 逻辑 IR。

失败自动修正: 校验不过时把错误原因回填给模型重试 (最多 max_attempts 次),
仍然不合法就明确失败, 不把猜测的结构拿去建表。
"""
from __future__ import annotations

import json
from typing import Optional

from askdata.ddl import ir

SYSTEM = """你是数据库建模助手。只输出一个 JSON 对象, 不要输出 DDL、不要解释、不要 markdown 代码块。
JSON 结构:
{"table": "英文表名", "schema": null, "comment": "表的中文说明",
 "columns": [{"name": "英文列名", "type": "逻辑类型", "length": 255, "precision": 18, "scale": 4,
              "nullable": true, "pk": false, "unique": false, "autoincrement": false,
              "default": "可选, 仅字面量", "comment": "中文含义"}],
 "indexes": [{"columns": ["列名"], "unique": false}],
 "relationships": [{"type": "英文大写关系类型", "from_label": "起点标签", "to_label": "终点标签",
                    "properties": ["关系属性名"]}]}
逻辑类型只能是: integer, bigint, smallint, decimal, varchar, text, boolean, date, timestamp, json, blob, uuid。
规则:
1. varchar 必须给 length (按样本最大长度留 2 倍余量, 下限 16); decimal 必须给 precision 与 scale;
2. 每张表要有且只有一个主键; 整型代理键用 autoincrement=true;
3. 金额、比率用 decimal, 日期用 date, 时刻用 timestamp, 长文本用 text, 中文短文本用 varchar;
4. 列名用 snake_case 英文, 业务含义写进 comment；
5. 用户未指定 schema 时必须输出 null，不能把“可选”等说明文字当作值；
6. 只有需求明确描述图关系时才输出 relationships；type/from_label/to_label 只能用字母数字下划线。"""


def _sample_digest(sample: dict, max_rows: int = 5) -> str:
    cols = sample.get("columns") or []
    rows = (sample.get("rows") or [])[:max_rows]
    trimmed = [[(str(v)[:40] if v is not None else None) for v in r] for r in rows]
    return json.dumps({"columns": cols, "sample_rows": trimmed}, ensure_ascii=False)


def build_prompt(intent: Optional[str], sample: Optional[dict], table: Optional[str], schema: Optional[str]) -> str:
    parts = []
    if intent:
        parts.append("建表需求: " + intent.strip()[:2000])
    if table:
        parts.append("指定表名: " + table)
    if schema:
        parts.append("目标 schema: " + schema)
    if sample:
        parts.append("数据样本 (列名与示例行, 据此确定字段类型与长度): " + _sample_digest(sample))
    parts.append("直接输出 JSON。")
    return "\n".join(parts)


def draft(llm, intent: Optional[str] = None, sample: Optional[dict] = None,
          table: Optional[str] = None, schema: Optional[str] = None, max_attempts: int = 2):
    user = build_prompt(intent, sample, table, schema)
    last_err = None
    usages = []
    for attempt in range(1, max_attempts + 1):
        prompt = user if last_err is None else f"{user}\n上一次输出不合法: {last_err}。请修正后重新输出完整 JSON。"
        # 单表 IR 通常只有数百 token；限制输出可避免本地模型在 JSON 模式下长时间续写空白/冗余内容。
        obj, usage = llm.complete_json(SYSTEM, prompt, max_tokens=1536)
        usages.append(usage)
        try:
            spec = ir.parse(obj)
            if table and spec.table != table or schema and spec.schema != schema:
                raise ir.DdlError("ddl.target_mismatch", "必须原样使用页面指定的表名和 schema")
            return spec, {"source": "intent", "attempts": attempt, "usage": usages, "model": llm.model}
        except ir.DdlError as e:
            last_err = e.message
    raise ir.DdlError("ddl.llm_invalid", f"模型输出连续 {max_attempts} 次不合法: {last_err}")
