"""解析真实链路: DeepSeek 生成解析代码 + 解析结果写入真实数据库 (默认跳过)。

  ASKDATA_LLM_PROVIDER=openai ASKDATA_LLM_BASE_URL=... ASKDATA_LLM_MODEL=deepseek-chat \
  ASKDATA_LLM_API_KEY=... ASKDATA_PARSE_LIVE=1 ASKDATA_DATASOURCES='{...}' \
    python -m pytest tests/test_parse_live.py -q
"""
import json
import os
import uuid

import pytest

from askdata import connectors
from askdata.compiler.execute import Connections
from askdata.parse import author, builtin, detect, load

REPORT = """试验报告 ZY-2026-001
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

DS = json.loads(os.environ.get("ASKDATA_DATASOURCES", "{}"))
SQL_CODES = [c for c, cfg in sorted(DS.items()) if cfg.get("type") in ("postgresql", "mysql", "dameng", "kingbase")]


def _llm():
    from askdata.planner.llm import from_env

    client = from_env()
    if client is None:
        pytest.skip("未配置 ASKDATA_LLM_PROVIDER")
    return client


def test_free_text_report_detected_as_needing_llm():
    d = detect.detect(REPORT)
    assert d["format"] in ("text", "kv")


def test_llm_codegen_parses_trial_report():
    llm = _llm()
    cols = ["seq", "sample_no", "max_temp", "hours", "result"]
    out = author.generate(llm, REPORT, instruction="每台样机一行, 从中文标签提取数值", columns=cols, max_attempts=3)
    assert out["preview"]["row_count"] == 3
    assert out["preview"]["columns"] == cols
    rows = out["preview"]["rows"]
    assert {r[1] for r in rows} == {"SN-001", "SN-002", "SN-003"}
    temp_i = cols.index("max_temp")
    assert abs(float(rows[0][temp_i]) - 36.5) < 1e-6
    assert out["code"].startswith("import") or "def parse" in out["code"]
    assert out["attempts"] >= 1


def test_llm_generated_code_reruns_on_full_text():
    llm = _llm()
    cols = ["seq", "sample_no", "max_temp", "hours", "result"]
    out = author.generate(llm, REPORT, columns=cols)
    from askdata.parse import sandbox

    full = sandbox.run(out["code"], REPORT + "\n序号：4\n样机编号：SN-004\n最高温度(℃)：39.0\n运行时长(h)：72\n结论：合格\n")
    assert full["row_count"] == 4 and full["rows"][3][1] == "SN-004"


def _drop(cfg, table):
    from askdata.ddl import compile as dd

    conn = connectors.get(cfg["type"]).opener(cfg, 15000, writable=True)
    try:
        with conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {dd.quote(table, cfg['type'])}")
        conn.commit()
    finally:
        conn.close()


@pytest.mark.skipif(os.environ.get("ASKDATA_PARSE_LIVE") != "1", reason="需要真实数据库")
@pytest.mark.parametrize("code", SQL_CODES)
def test_parse_load_creates_table_and_writes(code):
    conns = Connections(DS)
    csv = "seq,sample_no,max_temp,result\n1,SN-001,36.5,合格\n2,SN-002,41.2,复测\n3,SN-003,38.9,合格\n"
    frame = builtin.parse("csv", csv, {"delimiter": ","})
    table = f"zz_parse_{uuid.uuid4().hex[:8]}"
    try:
        out = load.load(conns, code, table, frame["columns"], frame["rows"], create=True)
        assert out["inserted"] == 3
        assert out["total_rows"] == 3
        from askdata import datasource as ds

        meta = ds.introspect(conns, code, profile=False)
        found = next(t for t in meta["tables"] if t["name"].lower() == table.lower())
        assert {c["name"].lower() for c in found["columns"]} == {"seq", "sample_no", "max_temp", "result"}
    finally:
        _drop(DS[code], table)
