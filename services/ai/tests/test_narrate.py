import datetime as dt
import json

import pytest

from askdata.compiler.compile import compile_plan
from askdata.compiler.execute import execute
from askdata.narrate import chart_spec, narrate, numbers_supported, window_label
from askdata.plan.validate import parse_plan
from askdata.semantic.model import SemanticModel
from conftest import AS_OF, ROOT


@pytest.fixture(scope="module")
def zj_model():
    return SemanticModel(json.loads((ROOT / "demo/zhongji/semantic_model.json").read_text(encoding="utf-8")))


def _run(model, plans, conns, code):
    p = plans[code]
    c = compile_plan(model, parse_plan(p), AS_OF)
    r = execute(c, conns).to_dict()
    r["windows"] = c.windows
    return p, r


def test_window_labels():
    assert window_label(["2026-08-01", "2026-09-01"]) == "2026年8月"
    assert window_label(["2026-04-01", "2026-07-01"]) == "2026年Q2"
    assert window_label(["2025-01-01", "2026-01-01"]) == "2025年"
    assert window_label(["2026-01-01", "2026-09-24"]) == "2026年1月1日–9月23日"


def test_yoy_narrative_numbers_are_supported(model, plans, conns):
    p, r = _run(model, plans, conns, "Q04")
    out = narrate(model, p, r)
    assert "250.4 万元" in out["text"] and "↑29.5%" in out["text"] and "消化类" in out["text"]
    assert numbers_supported(out["text"], r)
    assert out["chart"]["chart_type"] == "bar"


def test_every_acceptance_narrative_passes_number_check(model, plans, conns):
    for code in ["Q01", "Q02", "Q03", "Q05", "Q06", "Q07", "Q09", "Q10", "Q11", "Q12", "Q14", "Q15", "Q16", "Q17", "Q18"]:
        p, r = _run(model, plans, conns, code)
        out = narrate(model, p, r)
        assert numbers_supported(out["text"], r), (code, out["text"])


def test_number_check_rejects_invented_numbers(model, plans, conns):
    p, r = _run(model, plans, conns, "Q04")
    assert not numbers_supported("华东大区销售收入 260.4 万元", r)
    assert not numbers_supported("同比增长 35.0%", r)


def test_chart_types(model, plans, conns):
    assert chart_spec(*_run(model, plans, conns, "Q01"))["chart_type"] == "kpi"
    assert chart_spec(*_run(model, plans, conns, "Q02"))["chart_type"] == "line"
    assert chart_spec(*_run(model, plans, conns, "Q09"))["chart_type"] == "pie"
    assert chart_spec(*_run(model, plans, conns, "Q18"))["chart_type"] == "table"


def test_masked_column_gets_no_drill_followup(model, plans, conns):
    """脱敏的维度列: 叙述用脱敏后的值, 不给 “某某的趋势” 追问 (追问会按脱敏值筛选)。"""
    from askdata import masking
    p, r = _run(model, plans, conns, "Q08")
    plain = narrate(model, p, r)
    assert any(f.endswith("的退货率趋势") and not f.startswith("近") for f in plain["followups"])
    masked = narrate(model, p, masking.apply(r, [{"ref": "dim.customer_name", "mode": "mask"}]))
    assert not any(f.endswith("的退货率趋势") and not f.startswith("近") for f in masked["followups"])
    assert "*" in masked["text"]


def test_detail_answer_uses_value_labels(model, plans, conns):
    """过滤值有 value_labels 时, 结论里显示业务说法 (rejected → 拒收), 不显示存储值。"""
    p, r = _run(model, plans, conns, "Q18")
    out = narrate(model, p, r)
    assert out["text"] == "2026年8月拒收的生产批次共 2 条。", out["text"]


def test_ranked_narrative_follows_order_by_metric(zj_model):
    p = {"intent": "metric_query", "limit": 10,
         "metrics": [{"ref": "metric.zj_first_pass_rate"}, {"ref": "metric.zj_work_hours"}],
         "dimensions": [{"ref": "dim.zj_lab_name"}, {"ref": "dim.zj_staff_name"}],
         "order_by": [{"ref": "metric.zj_work_hours", "dir": "desc"}]}
    r = {"columns": [
            {"name": "zj_lab_name", "label": "实验室", "kind": "dimension", "ref": "dim.zj_lab_name"},
            {"name": "zj_staff_name", "label": "员工姓名", "kind": "dimension", "ref": "dim.zj_staff_name"},
            {"name": "zj_first_pass_rate", "label": "实验一次成功率", "kind": "metric", "ref": "metric.zj_first_pass_rate", "format": {"unit": "%", "decimals": 1}},
            {"name": "zj_work_hours", "label": "有效工时", "kind": "metric", "ref": "metric.zj_work_hours", "format": {"unit": "小时", "decimals": 1}},
         ],
         "rows": [["力学实验室", "甲", 0.85, 120.0], ["可靠性实验室", "乙", None, 110.0], ["环境实验室", "丙", None, 90.0]],
         "row_count": 3, "truncated": True, "warnings": ["null_ratio:zj_first_pass_rate", "null_ratio:zj_task_count"]}
    out = narrate(zj_model, p, r)
    assert out["text"].startswith("有效工时最高的实验室和员工姓名依次是：力学实验室·甲（有效工时 120.0 小时")
    assert out["text"].count("较多行缺少可比数据") == 1
    assert numbers_supported(out["text"], r)


def test_top1_single_row_uses_kpi_and_omits_truncation_note(zj_model):
    p = {"intent": "metric_query", "limit": 1, "metrics": [{"ref": "metric.zj_gross_profit"}],
         "dimensions": [{"ref": "dim.zj_catalog_name"}], "order_by": [{"ref": "metric.zj_gross_profit", "dir": "desc"}]}
    r = {"columns": [
            {"name": "zj_catalog_name", "label": "检测项目", "kind": "dimension", "ref": "dim.zj_catalog_name"},
            {"name": "zj_gross_profit", "label": "项目毛利", "kind": "metric", "ref": "metric.zj_gross_profit", "format": {"unit": "元"}},
         ],
         "rows": [["新能源电池包振动可靠性试验", 102121936.0]], "row_count": 1, "truncated": True, "warnings": []}
    out = narrate(zj_model, p, r)
    assert out["chart"]["chart_type"] == "kpi"
    assert "仅显示前" not in out["text"] and "1.02 亿元" in out["text"]
    assert numbers_supported(out["text"], r)


def test_time_and_dimension_narrative_names_period_and_skips_partial_sum(zj_model):
    p = {"intent": "metric_query", "limit": 100, "metrics": [{"ref": "metric.zj_revenue"}],
         "dimensions": [{"ref": "dim.zj_catalog_name"}],
         "time": {"dimension": None, "range": {"type": "to_date", "unit": "year"}, "grain": "month"},
         "order_by": [{"ref": "metric.zj_revenue", "dir": "desc"}]}
    r = {"columns": [
            {"name": "zj_catalog_name", "label": "检测项目", "kind": "dimension", "ref": "dim.zj_catalog_name"},
            {"name": "metric_time", "label": "时间(month)", "kind": "time", "ref": "dim.zj_bill_date"},
            {"name": "zj_revenue", "label": "营业收入", "kind": "metric", "ref": "metric.zj_revenue", "format": {"unit": "元"}},
         ],
         "rows": [["电池包试验", "2026-07-01", 19086960.0], ["电池包试验", "2026-11-01", 17602240.0],
                  ["底盘疲劳试验", "2026-07-01", 17019200.0], ["底盘疲劳试验", "2026-12-01", 8200000.0],
                  ["电池包试验", "2026-12-01", 6100000.0]],
         "row_count": 5, "truncated": False, "windows": {"cur": ["2026-01-01", "2026-12-15"]}, "warnings": []}
    out = narrate(zj_model, p, r)
    assert "2026-07 的电池包试验（1908.7 万元）" in out["text"]
    assert "最近一期（2026-12）最高为 底盘疲劳试验（820.0 万元）" in out["text"]
    assert "合计" not in out["text"]
    assert out["chart"] == {"chart_type": "line", "encoding": {"x": "metric_time", "y": ["zj_revenue"], "series": "zj_catalog_name"}}
    assert numbers_supported(out["text"], r)


def test_multi_metric_single_row_kpi_lists_all_values(zj_model):
    p = {"intent": "metric_query", "metrics": [{"ref": "metric.zj_revenue"}, {"ref": "metric.zj_gross_profit"}],
         "dimensions": []}
    r = {"columns": [
            {"name": "zj_revenue", "label": "营业收入", "kind": "metric", "ref": "metric.zj_revenue", "format": {"unit": "元"}},
            {"name": "zj_gross_profit", "label": "项目毛利", "kind": "metric", "ref": "metric.zj_gross_profit", "format": {"unit": "元"}},
         ],
         "rows": [[288000000.0, 145000000.0]], "row_count": 1, "truncated": False, "warnings": []}
    assert chart_spec(p, r) == {"chart_type": "kpi",
                                "encoding": {"value": "zj_revenue", "values": ["zj_revenue", "zj_gross_profit"], "delta": None}}


def test_single_dim_bar_includes_all_metrics(zj_model):
    p = {"intent": "metric_query", "metrics": [{"ref": "metric.zj_equip_utilization"}, {"ref": "metric.zj_space_utilization"}],
         "dimensions": [{"ref": "dim.zj_eam_lab_name"}]}
    r = {"columns": [
            {"name": "zj_eam_lab_name", "label": "设备所属实验室", "kind": "dimension", "ref": "dim.zj_eam_lab_name"},
            {"name": "zj_equip_utilization", "label": "设备开机率", "kind": "metric", "ref": "metric.zj_equip_utilization"},
            {"name": "zj_space_utilization", "label": "空间利用率", "kind": "metric", "ref": "metric.zj_space_utilization"},
         ],
         "rows": [["新能源检测室", 0.553, 0.598], ["电磁兼容室", 0.544, 0.605]],
         "row_count": 2, "truncated": False, "warnings": []}
    assert chart_spec(p, r) == {"chart_type": "bar",
                                "encoding": {"x": "zj_eam_lab_name", "y": ["zj_equip_utilization", "zj_space_utilization"],
                                             "horizontal": False}}


def test_grouped_bar_uses_order_by_metric(zj_model):
    p = {"intent": "metric_query", "limit": 10,
         "metrics": [{"ref": "metric.zj_first_pass_rate"}, {"ref": "metric.zj_work_hours"}],
         "dimensions": [{"ref": "dim.zj_lab_name"}, {"ref": "dim.zj_staff_name"}],
         "order_by": [{"ref": "metric.zj_work_hours", "dir": "desc"}]}
    r = {"columns": [
            {"name": "zj_lab_name", "label": "实验室", "kind": "dimension", "ref": "dim.zj_lab_name"},
            {"name": "zj_staff_name", "label": "员工姓名", "kind": "dimension", "ref": "dim.zj_staff_name"},
            {"name": "zj_first_pass_rate", "label": "实验一次成功率", "kind": "metric", "ref": "metric.zj_first_pass_rate"},
            {"name": "zj_work_hours", "label": "有效工时", "kind": "metric", "ref": "metric.zj_work_hours"},
         ],
         "rows": [["力学实验室", "甲", None, 120.0], ["力学实验室", "乙", 0.9, 110.0]],
         "row_count": 2, "truncated": False, "warnings": []}
    assert chart_spec(p, r) == {"chart_type": "grouped_bar",
                                "encoding": {"x": "zj_lab_name", "series": "zj_staff_name", "y": ["zj_work_hours"]}}
