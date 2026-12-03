#!/usr/bin/env python3
"""指标 2 验收: 37 个文本样本的格式识别与字段提取准确率 (需求 2-A1/2-A2/2-B2/2-C1)。

    services/ai/.venv/bin/python demo/verify_parse.py            # 需要 AI Plane 在 8101
    services/ai/.venv/bin/python demo/verify_parse.py --out var/parse-accuracy.json

样本在内存中生成 (含 GBK/BOM/CRLF/空行等脏数据, 不经 Git 存二进制), 以 content_base64
发给 AI Plane, 与内置的 ground truth 逐单元格比对。CSV/JSON/日志/Markdown/键值对与加分项
YAML、XML 走确定性规则; 自由文本、报告类和未预置格式走大模型生成解析代码 (需要模型密钥)。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone

AI = os.environ.get("ASKDATA_AI_URL", "http://127.0.0.1:8101")
TOKEN = os.environ.get("AI_PLANE_TOKEN", "dev-ai-plane-token")

CSV_DIRTY = '编号,名称,数量\r\n1,"液压泵, A 型",3\r\n\r\n2,"密封圈 ""O"" 型",12\r\n'
TRIAL = """试验报告 ZY-2026-001
试验日期：2026-10-20
环境温度：25℃

序号：1
样机编号：SN-001
最高温度(℃)：36.5
运行时长(h)：72
结论：合格

序号：2
样机编号：SN-002
最高温度(℃)：41.2
运行时长(h)：30
结论：复测

序号：3
样机编号：SN-003
最高温度(℃)：38.9
运行时长(h)：72
结论：合格
"""
FAULT = """故障归零报告 GZ-2026-014
产品：XX-3 液压泵
现象：连续运行 48 小时后压力波动超过 15%
原因：蓄能器氮气压力不足
措施：补充氮气至 8MPa 并复测

故障归零报告 GZ-2026-015
产品：YY-2 伺服阀
现象：零位漂移 0.3mA
原因：反馈线圈受潮
措施：更换线圈并做防潮处理
"""
XML = """<records>
  <record><id>1</id><name>液压泵</name><qty>3</qty></record>
  <record><id>2</id><name>伺服阀</name><qty>5</qty></record>
</records>
"""
XML_NS = """<ns:batchList xmlns:ns="http://hongchuang.example/zz">
  <ns:batch code="B1"><ns:item>甲</ns:item><ns:item>乙</ns:item></ns:batch>
  <ns:batch code="B2"><ns:item>丙</ns:item></ns:batch>
</ns:batchList>
"""
XML_TREE = '<config><server host="10.0.0.1"><port>8080</port><tls>true</tls></server></config>'
YAML_RECORDS = """# 产线批次清单
batches:
  - batch_no: B25010001
    product: 液压泵
    qty: 3
    note: "含, 逗号"
  - batch_no: B25010002
    product: 伺服阀
    qty: 5
"""
YAML_LIST = """- 批次号: B25010001
  数量: 3
  备注: null
- 批次号: B25010002
  数量: 5
"""
YAML_CONFIG = """service:
  name: 智治引擎
  limits:
    cpu: 2
    mem: 4G
  features:
    - federation
    - graphmine
"""
FIXED_WIDTH = """名称          数量  交期
液压泵          3   2026-10-30
伺服阀          5   2026-11-02
"""

# ---------------------------------------------------------------- 样本与 ground truth
S = []


def add(name, cls, encoding, text, fmt, columns=None, rows=None,
        instruction=None, cols_for_llm=None, expect_format=None, force_llm=False):
    S.append(dict(name=name, cls=cls, encoding=encoding, text=text, fmt=fmt,
                  columns=columns, rows=rows, instruction=instruction,
                  cols_for_llm=cols_for_llm, expect_format=expect_format or fmt,
                  force_llm=force_llm))


add("csv/basic.csv", "csv", "utf-8",
    "id,name,qty\n1,液压泵,3\n2,伺服阀,5\n3,密封圈,12\n", "csv",
    ["id", "name", "qty"], [["1", "液压泵", "3"], ["2", "伺服阀", "5"], ["3", "密封圈", "12"]])
add("csv/dirty_bom_crlf.csv", "csv", "utf-8-sig", CSV_DIRTY, "csv",
    ["编号", "名称", "数量"], [["1", "液压泵, A 型", "3"], ["2", '密封圈 "O" 型', "12"]])
add("csv/gbk.csv", "csv", "gbk",
    "编号,名称,部门\n1,张伟,华东销售\n2,李娜,质量管理\n", "csv",
    ["编号", "名称", "部门"], [["1", "张伟", "华东销售"], ["2", "李娜", "质量管理"]])
add("csv/semicolon.csv", "csv", "utf-8",
    "id;city;temp\n1;上海;36.5\n2;成都;28.1\n", "csv",
    ["id", "city", "temp"], [["1", "上海", "36.5"], ["2", "成都", "28.1"]])
add("csv/tab.tsv", "csv", "utf-8",
    "line\tstation\toutput\nA\t一号线\t120\nB\t二号线\t95\n", "csv",
    ["line", "station", "output"], [["A", "一号线", "120"], ["B", "二号线", "95"]])
add("csv/quoted_newline.csv", "csv", "utf-8",
    'id,remark\n1,"第一行\n第二行"\n2,正常\n', "csv",
    ["id", "remark"], [["1", "第一行\n第二行"], ["2", "正常"]])

add("json/array.json", "json", "utf-8",
    json.dumps([{"id": 1, "name": "液压泵", "score": 92.5},
                {"id": 2, "name": "伺服阀", "score": 88.0}], ensure_ascii=False), "json",
    ["id", "name", "score"], [[1, "液压泵", 92.5], [2, "伺服阀", 88.0]])
add("json/missing_keys.json", "json", "utf-8",
    json.dumps([{"id": 1, "ok": True}, {"id": 2, "ok": False, "note": None}]), "json",
    ["id", "ok", "note"], [[1, True, None], [2, False, None]])
add("json/wrapped.json", "json", "utf-8",
    json.dumps({"total": 2, "data": [{"id": 1, "qty": 3}, {"id": 2, "qty": 5}]}), "json",
    ["id", "qty"], [[1, 3], [2, 5]])
add("json/scalars.json", "json", "utf-8",
    json.dumps(["合格", "复测", "合格"], ensure_ascii=False), "json",
    ["col_1"], [["合格"], ["复测"], ["合格"]])
add("json/jsonl.jsonl", "json", "utf-8",
    '{"id":1,"qty":3}\n{"id":2,"qty":5}\n{"id":3,"qty":7}\n', "jsonl",
    ["id", "qty"], [[1, 3], [2, 5], [3, 7]])
add("json/jsonl_trailing_comma.jsonl", "json", "utf-8",
    '{"id":1,"name":"液压泵"},\n{"id":2,"name":"伺服阀"},\n', "jsonl",
    ["id", "name"], [[1, "液压泵"], [2, "伺服阀"]])

add("log/app.log", "log", "utf-8",
    "2026-10-20 08:15:03 INFO [scheduler] job=daily_etl status=started\n"
    "2026-10-20 08:15:09 ERROR [scheduler] job=daily_etl err=\"timeout after 6s\"\n", "log",
    ["timestamp", "level", "job", "status", "err", "message"],
    [["2026-10-20 08:15:03", "INFO", "daily_etl", "started", None, "scheduler"],
     ["2026-10-20 08:15:09", "ERROR", "daily_etl", None, "timeout after 6s", "scheduler"]])
add("log/chinese.log", "log", "utf-8",
    "2026-10-20 09:00:01 错误 模块=采集 任务=入库 说明=连接超时\n"
    "2026-10-20 09:00:03 信息 模块=采集 任务=入库 说明=已恢复\n", "log",
    ["timestamp", "level", "模块", "任务", "说明"],
    [["2026-10-20 09:00:01", "错误", "采集", "入库", "连接超时"],
     ["2026-10-20 09:00:03", "信息", "采集", "入库", "已恢复"]])
add("log/http.log", "log", "utf-8",
    "2026-10-21 10:22:31 WARN [http] path=/api/v1/query status=200 cost_ms=1831\n"
    "2026-10-21 10:22:45 INFO [http] path=/api/v1/me status=200 cost_ms=12\n", "log",
    ["timestamp", "level", "path", "status", "cost_ms", "message"],
    [["2026-10-21 10:22:31", "WARN", "/api/v1/query", "200", "1831", "http"],
     ["2026-10-21 10:22:45", "INFO", "/api/v1/me", "200", "12", "http"]])
add("log/audit.log", "log", "utf-8",
    "2026-10-21 11:00:00 INFO [audit] user=zhangwei action=export rows=128\n"
    "2026-10-21 11:01:02 INFO [audit] user=zhangwei action=query rows=4\n", "log",
    ["timestamp", "level", "user", "action", "rows", "message"],
    [["2026-10-21 11:00:00", "INFO", "zhangwei", "export", "128", "audit"],
     ["2026-10-21 11:01:02", "INFO", "zhangwei", "query", "4", "audit"]])
add("log/crlf_blank.log", "log", "utf-8",
    "2026-10-22 07:00:00 DEBUG [scan] step=1 total=3\r\n\r\n"
    "2026-10-22 07:00:02 DEBUG [scan] step=2 total=3\r\n", "log",
    ["timestamp", "level", "step", "total", "message"],
    [["2026-10-22 07:00:00", "DEBUG", "1", "3", "scan"],
     ["2026-10-22 07:00:02", "DEBUG", "2", "3", "scan"]])
add("log/mixed_levels.log", "log", "utf-8",
    "2026-10-22 12:00:00 INFO [svc] stage=load\n"
    "2026-10-22 12:00:05 WARN [svc] stage=load retries=1\n"
    "2026-10-22 12:00:09 ERROR [svc] stage=load retries=3 err=aborted\n", "log",
    ["timestamp", "level", "stage", "retries", "err", "message"],
    [["2026-10-22 12:00:00", "INFO", "load", None, None, "svc"],
     ["2026-10-22 12:00:05", "WARN", "load", "1", None, "svc"],
     ["2026-10-22 12:00:09", "ERROR", "load", "3", "aborted", "svc"]])

add("md/basic.md", "markdown", "utf-8",
    "# 库存\n\n| 物料 | 数量 | 库位 |\n|---|---|---|\n| 液压泵 | 3 | A-01 |\n| 伺服阀 | 5 | B-02 |\n", "markdown",
    ["物料", "数量", "库位"], [["液压泵", "3", "A-01"], ["伺服阀", "5", "B-02"]])
add("md/align.md", "markdown", "utf-8",
    "| id | name | score |\n|:---:|---:|---|\n| 1 | 液压泵 | 92.5 |\n| 2 | 伺服阀 | 88 |\n", "markdown",
    ["id", "name", "score"], [["1", "液压泵", "92.5"], ["2", "伺服阀", "88"]])
add("md/escaped_pipe.md", "markdown", "utf-8",
    "| 名称 | 规格 |\n| --- | --- |\n| 密封圈 A\\|B | 12mm |\n", "markdown",
    ["名称", "规格"], [["密封圈 A|B", "12mm"]])
add("kv/basic.kv", "kv", "utf-8",
    "主机: 10.0.0.12\n端口: 5432\n数据库: demo_erp\n", "kv",
    ["key", "value"], [["主机", "10.0.0.12"], ["端口", "5432"], ["数据库", "demo_erp"]])
add("kv/bullets.kv", "kv", "utf-8",
    "- 名称：液压泵\n- 型号：XX-3\n- 压力：8MPa\n", "kv",
    ["key", "value"], [["名称", "液压泵"], ["型号", "XX-3"], ["压力", "8MPa"]])
add("kv/equals.kv", "kv", "utf-8",
    "host=10.0.0.21\nuser=askdata_ro\nmode=readonly\n", "kv",
    ["key", "value"], [["host", "10.0.0.21"], ["user", "askdata_ro"], ["mode", "readonly"]])

# 加分项: YAML / XML 走确定性规则, 与 JSON/CSV 一样逐格比对, 不调用大模型
add("yaml/records.yaml", "yaml", "utf-8", YAML_RECORDS, "yaml",
    ["batch_no", "product", "qty", "note"],
    [["B25010001", "液压泵", 3, "含, 逗号"], ["B25010002", "伺服阀", 5, None]])
add("yaml/chinese_keys.yaml", "yaml", "utf-8", YAML_LIST, "yaml",
    ["批次号", "数量", "备注"], [["B25010001", 3, None], ["B25010002", 5, None]])
add("yaml/config_tree.yaml", "yaml", "utf-8", YAML_CONFIG, "yaml",
    ["path", "value"],
    [["service.name", "智治引擎"], ["service.limits.cpu", 2], ["service.limits.mem", "4G"],
     ["service.features[0]", "federation"], ["service.features[1]", "graphmine"]])
add("yaml/gbk.yaml", "yaml", "gbk", YAML_LIST, "yaml",
    ["批次号", "数量", "备注"], [["B25010001", 3, None], ["B25010002", 5, None]])
add("yaml/bom_crlf.yml", "yaml", "utf-8-sig", YAML_LIST.replace("\n", "\r\n"), "yaml",
    ["批次号", "数量", "备注"], [["B25010001", 3, None], ["B25010002", 5, None]])
add("xml/records.xml", "xml", "utf-8", XML, "xml",
    ["id", "name", "qty"], [["1", "液压泵", "3"], ["2", "伺服阀", "5"]])
add("xml/namespaced.xml", "xml", "utf-8", XML_NS, "xml",
    ["code", "item"], [["B1", '["甲", "乙"]'], ["B2", "丙"]])
add("xml/config_tree.xml", "xml", "utf-8", XML_TREE, "xml",
    ["path", "value"],
    [["/config/server@host", "10.0.0.1"], ["/config/server/port", "8080"],
     ["/config/server/tls", "true"]])
add("xml/gbk.xml", "xml", "gbk", XML, "xml",
    ["id", "name", "qty"], [["1", "液压泵", "3"], ["2", "伺服阀", "5"]])

# 试验报告/归零报告: 规则识别为键值对, 但重复字段块需要大模型按"每台样机/每份报告一行"重组
add("text/trial_report.txt", "report", "utf-8", TRIAL, "kv",
    instruction="每台样机一行, 从中文标签提取数值",
    cols_for_llm=["seq", "sample_no", "max_temp", "hours", "result"],
    rows=[["1", "SN-001", "36.5", "72", "合格"],
          ["2", "SN-002", "41.2", "30", "复测"],
          ["3", "SN-003", "38.9", "72", "合格"]], force_llm=True)
add("text/fault_report.txt", "report", "utf-8", FAULT, "kv",
    instruction="每份故障归零报告一行, 提取编号/产品/现象/原因/措施",
    cols_for_llm=["fault_no", "product", "phenomenon", "cause", "action"],
    rows=[["GZ-2026-014", "XX-3 液压泵", "连续运行 48 小时后压力波动超过 15%", "蓄能器氮气压力不足", "补充氮气至 8MPa 并复测"],
          ["GZ-2026-015", "YY-2 伺服阀", "零位漂移 0.3mA", "反馈线圈受潮", "更换线圈并做防潮处理"]],
    force_llm=True)

add("text/complaint.txt", "text", "utf-8",
    "2026年10月12日，华东销售张伟提交了一份客户投诉。液压泵在连续运行48小时后出现压力波动，"
    "波动幅度超过15%。经质量部李娜排查，确认原因是蓄能器氮气压力不足。整改措施为补充氮气至8MPa，"
    "责任人王强，计划2026年10月20日完成。\n", "text",
    instruction="从自然语言中提取投诉日期、提交人、原因、责任人、计划完成日期, 日期保留原文写法",
    cols_for_llm=["date", "reporter", "cause", "owner", "due"],
    rows=[["2026年10月12日", "张伟", "蓄能器氮气压力不足", "王强", "2026年10月20日"]])
add("text/test_plan.txt", "text", "utf-8",
    "高低温循环试验针对XX-3液压泵开展，共投入3台样机，每个循环12小时，总计50个循环，"
    "试验负责人王强，计划2026年11月5日开始。\n", "text",
    instruction="提取产品、样机数、单循环小时数、总循环数、负责人、开始日期, 日期保留原文写法",
    cols_for_llm=["product", "samples", "cycle_hours", "cycles", "owner", "start"],
    rows=[["XX-3液压泵", "3", "12", "50", "王强", "2026年11月5日"]])

UNPRESET_CASE = dict(name="text/fixed_width.txt", cls="text", encoding="utf-8", text=FIXED_WIDTH, fmt="text",
                     instruction="这是定宽报表, 按列宽切分成 名称/数量/交期 三列, 每行一条",
                     cols_for_llm=["name", "qty", "due"],
                     rows=[["液压泵", "3", "2026-10-30"], ["伺服阀", "5", "2026-11-02"]])

# ---------------------------------------------------------------- HTTP


def post(path, body, timeout=180):
    req = urllib.request.Request(
        AI + path, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + TOKEN})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def payload(sample):
    data = sample["text"].encode(sample["encoding"])
    return {"file_name": sample["name"], "content_base64": base64.b64encode(data).decode()}


# ---------------------------------------------------------------- 比对


def norm(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v)
    try:
        return float(s)
    except ValueError:
        pass
    m = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日", s)
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else s


def eq(a, b):
    a, b = norm(a), norm(b)
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) < 1e-9
    return a == b


def compare(expected_rows, actual_rows):
    """逐单元格比对；行数一致性由调用方单独验证。"""
    total = sum(len(r) for r in expected_rows)
    hit = 0
    for i, exp in enumerate(expected_rows):
        act = actual_rows[i] if i < len(actual_rows) else []
        for j, want in enumerate(exp):
            if j < len(act) and eq(act[j], want):
                hit += 1
    return hit, total


def run_sample(s, include_values=False):
    # 即使请求失败也将预期单元格计入分母，不能靠遗漏失败样本抬高准确率。
    res = {"name": s["name"], "class": s["cls"], "expected_format": s["fmt"],
           "cell_hit": 0, "cell_total": sum(len(row) for row in s["rows"]),
           "columns_ok": False, "rows_ok": False}
    try:
        d = post("/internal/v1/parse/detect", {**payload(s), "limit": 100})
    except urllib.error.HTTPError as e:
        res.update(error=f"detect {e.code}: {e.read().decode()[:200]}")
        return res
    res["format"] = d["detect"]["format"]
    res["confidence"] = d["detect"]["confidence"]
    res["format_ok"] = d["detect"]["format"] == s["fmt"]
    if s["cls"] == "text" or s.get("force_llm"):
        try:
            g = post("/internal/v1/parse/codegen", {
                **payload(s), "instruction": s["instruction"],
                "columns": s["cols_for_llm"], "max_attempts": 3, "limit": 100})
        except urllib.error.HTTPError as e:
            res.update(error=f"codegen {e.code}: {e.read().decode()[:300]}")
            return res
        frame = g["preview"]
        res["attempts"] = g.get("attempts", 0)
        res["fixed"] = bool(g.get("fixed"))
        res["code_lines"] = len((g.get("code") or "").splitlines())
        res["review"] = g.get("review")
    else:
        frame = d["parse"]
        if d["requires_llm"]:
            res["error"] = "builtin parser asked for LLM unexpectedly"
            return res
    res["columns"] = frame.get("columns", [])
    rows = frame.get("rows", [])
    if include_values:
        res["actual_rows"] = rows
        res["expected_rows"] = s["rows"]
    res["row_count"] = len(rows)
    res["expected_row_count"] = len(s["rows"])
    res["rows_ok"] = len(rows) == len(s["rows"])
    want_cols = s.get("columns") or s.get("cols_for_llm") or []
    res["columns_ok"] = all(eq(a, b) for a, b in zip(res["columns"], want_cols)) \
        and len(res["columns"]) == len(want_cols)
    hit, total = compare(s["rows"], rows)
    res["cell_hit"], res["cell_total"] = hit, total
    res["ok"] = bool(res["format_ok"] and res["columns_ok"] and res["rows_ok"] and hit == total)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="var/parse-accuracy.json")
    args = ap.parse_args()

    results = []
    for s in S:
        r = run_sample(s)
        results.append(r)
        flag = "OK " if r.get("ok") else "FAIL"
        extra = r.get("error", "")
        print(f"{flag} {r['name']:<28} {r.get('format','?'):<9} "
              f"cells {r.get('cell_hit',0)}/{r.get('cell_total',0)} {extra}", flush=True)

    # 2-A1 的四类文本: Markdown 表格与键值对同属"表格类"合并统计; YAML/XML 是加分项, 合并按"新格式"统计
    def class_key(cls):
        if cls in ("markdown", "kv"):
            return "markdown+kv"
        return "yaml+xml" if cls in ("yaml", "xml") else cls

    classes = {}
    for r in results:
        key = class_key(r["class"])
        c = classes.setdefault(key, {"n": 0, "fmt": 0, "cells": 0, "hits": 0, "ok": 0,
                                     "column_mismatches": 0, "row_count_mismatches": 0})
        c["n"] += 1
        c["fmt"] += 1 if r.get("format_ok") else 0
        c["ok"] += 1 if r.get("ok") else 0
        c["cells"] += r.get("cell_total", 0)
        c["hits"] += r.get("cell_hit", 0)
        c["column_mismatches"] += not r.get("columns_ok", False)
        c["row_count_mismatches"] += not r.get("rows_ok", False)

    # 2-A1 识别率 ≥90%; 2-A2 结构化 100%, 半结构化/自由文本 ≥85%
    fmt_min = {"csv": .9, "json": .9, "log": .9, "markdown+kv": .9, "yaml+xml": 1.0}
    cell_min = {"csv": 1.0, "json": 1.0, "markdown+kv": 1.0, "yaml+xml": 1.0,
                "log": .85, "report": .85, "text": .85}
    failures = []
    print("\n类别           样本  格式识别   字段准确率   全部正确   门槛")
    for name, c in classes.items():
        facc = c["fmt"] / c["n"]
        cacc = c["hits"] / c["cells"] if c["cells"] else 0
        ok = (facc >= fmt_min.get(name, 1.0) and cacc >= cell_min.get(name, 1.0)
              and not c["column_mismatches"] and not c["row_count_mismatches"])
        if not ok:
            failures.append(name)
        print(f"{name:<14} {c['n']:>3}   {c['fmt']:>4}/{c['n']:<4}  {cacc:>9.1%}   "
              f"{c['ok']:>4}/{c['n']}   {'通过' if ok else '未通过'}")

    unpreset = run_sample(UNPRESET_CASE)
    print(f"\n2-C1 未预置格式(定宽报表, 大模型生成代码): "
          f"{'OK' if unpreset.get('ok') else 'FAIL'} rows={unpreset.get('row_count')} "
          f"attempts={unpreset.get('attempts')}")
    print(f"2-B1 自动修复案例: 大模型重试路径由 tests/test_parse.py 覆盖; "
          f"本次自由文本最大尝试次数 {max([r.get('attempts', 0) for r in results] or [0])}")

    out = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ai": AI,
           "classes": classes, "samples": results, "unpreset_c1": unpreset}
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("\n写入", args.out)
    failed = [r["name"] for r in results if not r.get("ok")]
    if failed:
        print("未逐格命中的样本:", ", ".join(failed))
    if failures or not unpreset.get("ok"):
        print("未达标:", ", ".join(failures + ([] if unpreset.get("ok") else ["unpreset-2-C1"])))
        sys.exit(1)


if __name__ == "__main__":
    main()
