#!/usr/bin/env python3
"""中机实验 知识库 + 智能问数 端到端联调验证 (走 Core 真实 SSE 问数链路)。

    services/ai/.venv/bin/python demo/zhongji/verify_kb.py
    services/ai/.venv/bin/python demo/zhongji/verify_kb.py --probe   # 只打印实际路由与回答, 不做断言

覆盖三类演示路径:
  A. 知识类问法 → 直接按资料回答 (intent=doc_answer), 校验引用文档与关键事实 (Word/Excel/PDF/PPT 四种格式);
  B. 数据类问法 → 照常动态生成 SQL (intent=metric_query), 不被知识库截胡;
  C. 未定义数据指标 → 拒答 (status=rejected) 并附相关知识库资料 (related)。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import httpx

CORE = os.environ.get("ASKDATA_CORE_URL", "http://127.0.0.1:3000").rstrip("/")

MANUAL = "中机实验检测指标与经营口径手册"
EQUIP = "实验室设备操作规程与维保制度"
PRICING = "测试项目收费标准与折扣规则"
AWARD = "2026年度实验室绩效考核与评优表彰办法"
SOP = "主要检测项目作业指导书汇编"
SAFETY = "实验室安全管理制度"

CASES = [
    {"code": "K01", "q": "实验一次成功率是怎么算的？", "kind": "doc", "doc": MANUAL, "any": ["已完成", "一次通过"]},
    {"code": "K02", "q": "项目毛利怎么计算？检测成本包括哪些？", "kind": "doc", "doc": MANUAL, "all": ["不含税", "350"]},
    {"code": "K03", "q": "A级客户做明星项目的折扣上限是多少？加急怎么收费？", "kind": "doc", "doc": PRICING, "any": ["8%"]},
    {"code": "K04", "q": "TC004新能源电池包振动可靠性试验的标准单价是多少？", "kind": "doc", "doc": PRICING, "any": ["134000", "13.4万"]},
    {"code": "K05", "q": "瓶颈设备和老旧设备的开机率有什么规定？", "kind": "doc", "doc": EQUIP, "any": ["83.7%", "85%"]},
    {"code": "K06", "q": "质量之星评选有什么规定？为什么不是一次成功率最高的人当选？", "kind": "doc", "doc": AWARD, "all": ["沈雅琴", "OOS"]},
    {"code": "K07", "q": "TC008风电齿轮箱试验的执行标准和油温要求是什么？", "kind": "doc", "doc": SOP, "all": ["45", "GB/T"]},
    {"code": "K08", "q": "发生严重实验异常(OOS)怎么处理？", "kind": "doc", "doc": SAFETY, "any": ["CAPA"]},
    {"code": "D01", "q": "各实验室设备开机率和空间利用率排名", "kind": "data", "any": ["新能源检测室", "55.3%"]},
    {"code": "R01", "q": "今年客户的应收账款周转天数是多少？", "kind": "related", "doc": PRICING},
]


def ask_stream(client: httpx.Client, conv_id: int, question: str) -> dict:
    events: list[tuple[str, dict]] = []
    with client.stream("POST", f"/conversations/{conv_id}/ask", json={"question": question}, timeout=120.0) as resp:
        resp.raise_for_status()
        ev, data_lines = None, []
        for line in resp.iter_lines():
            if line.startswith("event:"):
                ev = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
            elif line == "" and ev:
                payload = json.loads("\n".join(data_lines)) if data_lines else {}
                events.append((ev, payload))
                ev, data_lines = None, []
    out = {"events": events}
    for ev, payload in events:
        if ev == "run":
            out["run_id"] = payload.get("run_id")
        elif ev in ("answer", "clarify", "error"):
            out["last"] = ev
            out["payload"] = payload
    return out


def check(case: dict, res: dict) -> tuple[bool, str]:
    ev = res.get("last")
    p = res.get("payload") or {}
    text = p.get("text") or ""
    if ev == "error":
        return False, f"SSE error: {p}"
    if case["kind"] == "doc":
        doc = (p.get("doc") or {})
        if not doc:
            return False, f"期望按资料回答, 实际事件={ev} intent文本={text[:80]}"
        cited_titles = [s.get("title", "") for s in doc.get("sources", []) if s.get("cited")]
        if not any(case["doc"] in t for t in cited_titles):
            return False, f"引用文档不符: {cited_titles} (mode={doc.get('mode')})"
        missing = [w for w in case.get("all", []) if w not in text]
        if missing:
            return False, f"回答缺少关键词 {missing}: {text[:120]}"
        if case.get("any") and not any(w in text for w in case["any"]):
            return False, f"回答未命中任一关键词 {case['any']}: {text[:120]}"
        return True, f"引用[{doc.get('mode')}] {'、'.join(cited_titles)}"
    if case["kind"] == "data":
        if "doc" in p or ev != "answer" or p.get("reject"):
            return False, f"数据问题被知识库截胡: ev={ev} doc={bool(p.get('doc'))}"
        if case.get("any") and not any(w in text for w in case["any"]):
            return False, f"数据回答异常: {text[:120]}"
        return True, "正常走 SQL 问数"
    if case["kind"] == "related":
        if not p.get("reject"):
            return False, f"期望拒答未定义指标, 实际 ev={ev}: {text[:100]}"
        titles = [s.get("title", "") for s in (p.get("related") or [])]
        if not any(case["doc"] in t for t in titles):
            return False, f"拒答未附相关资料 {case['doc']}: {titles}"
        return True, f"拒答并附资料: {'、'.join(titles)}"
    return False, f"unknown kind {case['kind']}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true", help="只打印实际回答与引用, 不判定失败")
    ap.add_argument("--only", help="只跑指定编号, 逗号分隔, 如 K01,K03,D01")
    args = ap.parse_args()

    cases = CASES
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in CASES if c["code"] in wanted]

    passed = 0
    with httpx.Client(base_url=CORE + "/api/v1", timeout=120.0) as client:
        client.post("/auth/login", json={"username": "admin", "password": "demo123"}).raise_for_status()
        conv = client.post("/conversations", json={"title": "中机实验知识库+问数验证"}).json()
        conv_id = conv["id"]
        print(f"Core={CORE} conversation=#{conv_id} 用例数={len(cases)}\n")
        for c in cases:
            t0 = time.monotonic()
            try:
                res = ask_stream(client, conv_id, c["q"])
                ok, msg = check(c, res)
            except Exception as e:  # noqa: BLE001
                res, ok, msg = {}, False, f"异常: {e}"
            ms = int((time.monotonic() - t0) * 1000)
            p = res.get("payload") or {}
            text = (p.get("text") or "").replace("\n", " ")
            passed += int(ok)
            mark = "PASS" if ok else ("INFO" if args.probe else "FAIL")
            print(f"[{mark}] {c['code']} {ms:5d}ms  {c['q']}")
            print(f"       {msg}")
            print(f"       答: {text[:220]}\n")

    print(f"结果: {passed}/{len(cases)} 通过")
    if args.probe:
        return 0
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
