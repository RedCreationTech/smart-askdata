"""为从 Schema 生成的草稿补全中文名称 (01 §4 “从 Schema 生成草稿”)。

扫描到的表/字段常常没有注释, 生成的数据集与维度只能用英文表名、列名作名称, 业务人员看不懂, 问数时也对不上说法。
这里把表名、列名、类型、注释与少量样本值交给大模型, 请它给出 2–10 字的中文业务名称。

- 只给建议: 结果返回给 Core, 由建模师在界面上确认 (可逐个修改或取消) 后才写入工作区草稿, 发布后生效。
- 看不出含义时模型返回 null, 不硬猜; 不含汉字、过长的名称丢弃。
- 不配置大模型时不可用 (接口返回 409 llm.unavailable), 草稿保留原名称。
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable

import httpx

from askdata.planner import llm as llm_mod

PROMPT_VERSION = "labels@1"
BATCH = 40          # 每次调用的对象数 (输出约 30 token/个, 留在 max_tokens 之内)
PARALLEL = 4

SYSTEM = """你是企业数据建模助手, 为数据库里的表和字段起中文业务名称, 业务人员会在问数系统里看到并用这些名称提问。
要求:
- 每个名称 2–10 个字, 用业务人员的叫法; 常见英文缩写 (SKU、GMP、OTC 等) 可以保留。
- 不要带 “表”“字段”“ID”“列” 等技术词; 编号类字段叫 “…编号”, 日期类叫 “…日期” 或 “…时间”。
- kind=dataset 是表: 用业务实体或业务事件, 如 销售订单、客户、生产批次、检验结果。
- kind=dimension 是字段: 结合所在的表 (table) 理解, 如 sales_order.status → 订单状态; 样本值 (samples) 可以帮助判断。
- 同一张表里的字段名称不要重复。
- 看不出含义时 label 给 null, 不要猜。
只输出 JSON: {"labels": [{"ref": "<原样返回>", "label": "<中文名称>" 或 null}]}, 不要输出其他内容。"""

_CJK = re.compile(r"[一-鿿]")
# 只去掉明确的技术后缀; 不能简单去掉结尾的 “表” (销售代表、报表)
_TECH = re.compile(r"(?:(?<=数据|信息|明细|记录|档案)表|字段)$")


def has_cjk(s) -> bool:
    return isinstance(s, str) and bool(_CJK.search(s))


def clean_label(label) -> str | None:
    """模型给的名称: 去空白与引号、去掉结尾的 “字段” 与 “信息表/明细表…” 的 “表”; 不含汉字或超过 16 个字符时丢弃。"""
    if not isinstance(label, str):
        return None
    x = _TECH.sub("", label.strip().strip("\"'“”‘’「」`").strip())
    if not x or len(x) > 16 or not has_cjk(x):
        return None
    return x


def _item_prompt(it: dict) -> dict:
    out = {"ref": it["ref"], "kind": it["kind"], "name": it.get("name")}
    for k in ("table", "table_label", "comment", "data_type"):
        if it.get(k):
            out[k] = it[k]
    samples = [str(s)[:30] for s in (it.get("samples") or [])[:5]]
    if samples:
        out["samples"] = samples
    return out


def _batches(xs: list, n: int) -> Iterable[list]:
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def suggest(client: llm_mod.LLMClient, items: list[dict]) -> tuple[list[dict], list[dict]]:
    """items: [{ref, kind: dataset|dimension, name, table?, table_label?, comment?, data_type?, samples?}]
    → ([{ref, label 或 None}] 与输入同序, llm_calls)。分批并行调用; 某一批失败时该批结果为 None, 其余照常。"""
    wanted = {it["ref"] for it in items}

    def one(chunk: list[dict]):
        user = json.dumps({"items": [_item_prompt(it) for it in chunk]}, ensure_ascii=False)
        try:
            return llm_mod.timed_call(client, "labels", PROMPT_VERSION, "", SYSTEM, user)
        except (llm_mod.LLMError, httpx.HTTPError, KeyError, ValueError):
            return None

    chunks = list(_batches(items, BATCH))
    if len(chunks) <= 1:
        results = [one(c) for c in chunks]
    else:
        with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
            results = list(pool.map(one, chunks))
    got: dict[str, str] = {}
    calls: list[dict] = []
    for r in results:
        if r is None:
            continue
        obj, call = r
        calls.append(call.to_dict())
        for x in obj.get("labels") or []:
            if isinstance(x, dict) and x.get("ref") in wanted:
                lbl = clean_label(x.get("label"))
                if lbl:
                    got[x["ref"]] = lbl
    return [{"ref": it["ref"], "label": got.get(it["ref"])} for it in items], calls
