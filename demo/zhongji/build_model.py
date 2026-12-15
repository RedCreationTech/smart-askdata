#!/usr/bin/env python3
"""生成中机实验语义模型 demo/zhongji/semantic_model.json（表/列名直接取自 schema.py，防漂移）。

    python3 demo/zhongji/build_model.py
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import schema as zj  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "semantic_model.json")

DATASOURCES = [
    {"code": "zj_lims", "name": "中机实验 LIMS 经营与实验库 (达梦 DM8)", "type": "dameng",
     "conn": {"host": "{{ZZ_HOST}}", "port": "{{ZZ_DM_PORT}}", "database": "ZHONGJI", "user": "askdata_ro"},
     "password_env": "ZZ_DM_RO_PASSWORD", "max_rows": 10000, "timeout_ms": 30000},
    {"code": "zj_eam", "name": "中机实验 设备与空间库 (PostgreSQL)", "type": "postgresql",
     "conn": {"host": "{{ZZ_HOST}}", "port": "{{ZZ_PG_PORT}}", "database": "{{ZZ_DB}}", "user": "askdata_ro"},
     "password_env": "RO_PASSWORD", "max_rows": 10000, "timeout_ms": 30000},
    {"code": "zj_kg", "name": "中机实验 业务本体知识图谱 (Neo4j)", "type": "neo4j",
     "conn": {"host": "{{ZZ_HOST}}", "port": "{{ZZ_NEO4J_PORT}}", "user": "neo4j"},
     "password_env": "ZZ_PASSWORD", "max_rows": 50000, "timeout_ms": 30000},
]

# (table, label, pk, grain, default_time_dim, detail_fields)
DATASET_META = {
    "customer": ("客户档案", ["customer_id"], "一个客户", None, ["dim.zj_customer_name", "dim.zj_industry", "dim.zj_customer_level", "dim.zj_region"]),
    "customer_contact": ("客户联系人", ["contact_id"], "一个联系人", None, None),
    "test_catalog": ("检测项目目录", ["catalog_id"], "一个检测项目", None, ["dim.zj_catalog_name", "dim.zj_catalog_category", "dim.zj_difficulty"]),
    "entrust_order": ("委托单", ["order_id"], "一张委托单", "dim.zj_order_date", ["dim.zj_order_no", "dim.zj_customer_name", "dim.zj_project_no", "dim.zj_order_date", "dim.zj_order_status"]),
    "entrust_item": ("委托明细", ["item_id"], "委托单中的一个检测项目", "dim.zj_order_date", None),
    "quotation": ("报价单", ["quote_id"], "一张报价单", None, None),
    "contract": ("检测合同", ["contract_id"], "一个项目的合同", "dim.zj_signed_date", None),
    "settlement_bill": ("结算账单", ["bill_id"], "一张委托单的结算账单", "dim.zj_bill_date", ["dim.zj_bill_no", "dim.zj_project_no", "dim.zj_customer_name", "dim.zj_bill_date", "dim.zj_bill_status"]),
    "sample_receive": ("样品接收", ["sample_id"], "一件接收样品", "dim.zj_received_at", ["dim.zj_sample_no", "dim.zj_sample_name", "dim.zj_received_at", "dim.zj_sample_state"]),
    "sample_transfer": ("样品流转", ["transfer_id"], "一次样品流转", "dim.zj_transfer_at", None),
    "sample_retention": ("留样管理", ["retention_id"], "一件留样", None, None),
    "test_project": ("测试项目实例", ["project_id"], "一个对外测试项目", "dim.zj_project_start", ["dim.zj_project_no", "dim.zj_project_name", "dim.zj_catalog_name", "dim.zj_staff_name", "dim.zj_project_state"]),
    "lab_task": ("实验任务", ["task_id"], "一项实验任务", "dim.zj_task_finished", ["dim.zj_task_no", "dim.zj_project_no", "dim.zj_catalog_name", "dim.zj_staff_name", "dim.zj_task_state", "dim.zj_first_pass"]),
    "task_assignment": ("任务派工", ["assign_id"], "一次任务派工", "dim.zj_assigned_at", None),
    "raw_record": ("实验原始记录", ["record_id"], "一项任务的原始记录", None, None),
    "lab_result": ("实验结果明细", ["result_id"], "一个检测参数结果", "dim.zj_tested_at", ["dim.zj_result_item", "dim.zj_result_pass", "dim.zj_tested_at"]),
    "result_review": ("结果复核", ["review_id"], "一次结果复核", "dim.zj_reviewed_at", None),
    "report_draft": ("报告编制", ["report_id"], "一份检测报告", "dim.zj_report_created", ["dim.zj_report_no", "dim.zj_project_no", "dim.zj_report_created"]),
    "report_approve": ("报告审批签发", ["approve_id"], "一次报告签发", "dim.zj_approved_at", None),
    "report_delivery": ("报告交付", ["delivery_id"], "一次报告交付", "dim.zj_delivered_at", None),
    "department": ("实验室与部门", ["lab_code"], "一个部门", None, None),
    "employee": ("员工档案", ["staff_no"], "一名员工", None, ["dim.zj_staff_no", "dim.zj_staff_name", "dim.zj_lab_name", "dim.zj_job_title", "dim.zj_skill_level"]),
    "staff_cert": ("人员资质证书", ["cert_id"], "一张人员证书", None, None),
    "staff_workhour": ("人员工时", ["wh_id"], "员工某日某项目工时", "dim.zj_work_date", None),
    "test_method": ("标准方法", ["method_code"], "一个标准方法", None, None),
    "method_version": ("方法版本", ["mv_id"], "方法的一个版本", None, None),
    "reagent_lot": ("试剂耗材批号", ["reagent_id"], "一批试剂耗材", None, None),
    "consumable_usage": ("耗材领用", ["usage_id"], "一次耗材领用", None, None),
    "oos_record": ("实验异常OOS", ["oos_id"], "一次实验异常", "dim.zj_oos_found", ["dim.zj_oos_no", "dim.zj_catalog_name", "dim.zj_oos_level", "dim.zj_oos_cause", "dim.zj_oos_found"]),
    "quality_complaint": ("客户投诉", ["complaint_id"], "一次客户投诉", "dim.zj_complaint_at", None),
    "internal_audit": ("内部审核", ["audit_id"], "一次内审", None, None),
    "capa_action": ("纠正预防措施", ["capa_id"], "一项纠正措施", None, None),
    "kb_sop_doc": ("SOP文档登记", ["doc_id"], "一份SOP", None, None),
    "kb_standard_doc": ("标准规范登记", ["std_id"], "一份标准", None, None),
    "metric_dict": ("指标口径字典", ["metric_code"], "一个指标口径", None, None),
    "award_rule": ("评优表彰规则", ["rule_id"], "一条评优规则", None, ["dim.zj_award_name"]),
    # PG
    "equip_category": ("设备类别", ["category_id"], "一类设备", None, None),
    "equipment": ("设备台账", ["equip_id"], "一台设备", None, ["dim.zj_equip_code", "dim.zj_equip_name", "dim.zj_equip_category", "dim.zj_eam_lab_name", "dim.zj_equip_status"]),
    "lab_space": ("实验室与场地空间", ["space_code"], "一个场地", None, None),
    "equip_booking": ("设备预约", ["booking_id"], "一次设备预约", None, None),
    "equip_schedule": ("设备排程", ["schedule_id"], "一台设备一天的排程", "dim.zj_shift_date", None),
    "equip_power_log": ("设备开关机日志", ["power_id"], "一次开关机记录", "dim.zj_power_on_at", None),
    "equip_run_log": ("设备运行机时日志", ["run_id"], "一段设备运行记录", "dim.zj_run_date", ["dim.zj_equip_name", "dim.zj_project_no", "dim.zj_run_date", "dim.zj_run_hours"]),
    "equip_status_log": ("设备状态变更", ["status_id"], "一次状态变更", None, None),
    "equip_alarm": ("设备故障报警", ["alarm_id"], "一次设备报警", "dim.zj_alarm_at", ["dim.zj_equip_name", "dim.zj_alarm_level", "dim.zj_alarm_at"]),
    "maint_order": ("设备维修工单", ["order_no"], "一张维修工单", "dim.zj_reported_at", ["dim.zj_maint_order_no", "dim.zj_equip_name", "dim.zj_maint_type", "dim.zj_downtime_hours"]),
    "calib_record": ("设备计量校准", ["calib_id"], "一次计量校准", "dim.zj_calib_date", ["dim.zj_equip_name", "dim.zj_calib_date", "dim.zj_valid_until", "dim.zj_calib_result"]),
    "space_usage_log": ("场地空间占用日志", ["usage_id"], "一个场地一天的占用", "dim.zj_usage_date", None),
}

# (from, to, from_col, to_col)
RELATIONSHIPS = [
    ("customer_contact", "customer", "customer_id", "customer_id"),
    ("entrust_order", "customer", "customer_id", "customer_id"),
    ("entrust_item", "entrust_order", "order_id", "order_id"),
    ("entrust_item", "test_catalog", "catalog_id", "catalog_id"),
    ("test_catalog", "test_method", "method_code", "method_code"),
    ("quotation", "entrust_order", "order_id", "order_id"),
    ("contract", "customer", "customer_id", "customer_id"),
    ("contract", "test_project", "project_no", "project_no"),
    ("settlement_bill", "entrust_order", "order_id", "order_id"),
    ("settlement_bill", "test_project", "project_no", "project_no"),
    ("sample_receive", "entrust_order", "order_id", "order_id"),
    ("sample_receive", "test_catalog", "catalog_id", "catalog_id"),
    ("sample_transfer", "sample_receive", "sample_no", "sample_no"),
    ("sample_retention", "sample_receive", "sample_no", "sample_no"),
    ("test_project", "test_catalog", "catalog_id", "catalog_id"),
    ("test_project", "employee", "lead_staff_no", "staff_no"),
    ("lab_task", "test_project", "project_no", "project_no"),
    ("lab_task", "test_catalog", "catalog_id", "catalog_id"),
    ("lab_task", "employee", "assignee_no", "staff_no"),
    ("lab_task", "test_method", "method_code", "method_code"),
    ("task_assignment", "lab_task", "task_id", "task_id"),
    ("raw_record", "lab_task", "task_id", "task_id"),
    ("lab_result", "lab_task", "task_id", "task_id"),
    ("result_review", "lab_task", "task_id", "task_id"),
    ("report_draft", "test_project", "project_no", "project_no"),
    ("report_approve", "report_draft", "report_no", "report_no"),
    ("report_delivery", "report_draft", "report_no", "report_no"),
    ("employee", "department", "lab_code", "lab_code"),
    ("staff_cert", "employee", "staff_no", "staff_no"),
    ("staff_workhour", "employee", "staff_no", "staff_no"),
    ("method_version", "test_method", "method_code", "method_code"),
    ("consumable_usage", "lab_task", "task_id", "task_id"),
    ("consumable_usage", "reagent_lot", "reagent_id", "reagent_id"),
    ("oos_record", "lab_task", "task_id", "task_id"),
    ("quality_complaint", "entrust_order", "order_no", "order_no"),
    ("internal_audit", "department", "lab_code", "lab_code"),
    ("capa_action", "internal_audit", "audit_id", "audit_id"),
    ("kb_standard_doc", "test_method", "method_code", "method_code"),
    # PG 设备与空间
    ("equipment", "equip_category", "category_id", "category_id"),
    ("equipment", "lab_space", "space_code", "space_code"),
    ("equip_booking", "equipment", "equip_code", "equip_code"),
    ("equip_schedule", "equipment", "equip_code", "equip_code"),
    ("equip_power_log", "equipment", "equip_code", "equip_code"),
    ("equip_run_log", "equipment", "equip_code", "equip_code"),
    ("equip_status_log", "equipment", "equip_code", "equip_code"),
    ("equip_alarm", "equipment", "equip_code", "equip_code"),
    ("maint_order", "equipment", "equip_code", "equip_code"),
    ("calib_record", "equipment", "equip_code", "equip_code"),
    ("space_usage_log", "equipment", "equip_code", "equip_code"),
]

# (ref, label, table, expr, type, extra)
DIMENSIONS = [
    ("dim.zj_customer_name", "客户名称", "customer", "customer_name", "categorical", {"value_index": True}),
    ("dim.zj_industry", "客户行业", "customer", "industry", "categorical", {"value_index": True}),
    ("dim.zj_customer_level", "客户等级", "customer", "customer_level", "categorical", {"value_index": True}),
    ("dim.zj_region", "客户区域", "customer", "region", "categorical", {"value_index": True}),
    ("dim.zj_catalog_name", "检测项目", "test_catalog", "catalog_name", "categorical", {"value_index": True}),
    ("dim.zj_catalog_category", "检测项目类别", "test_catalog", "category", "categorical", {"value_index": True}),
    ("dim.zj_difficulty", "技术难度", "test_catalog", "difficulty", "categorical", {"value_index": True}),
    ("dim.zj_order_no", "委托单号", "entrust_order", "order_no", "categorical", {}),
    ("dim.zj_order_date", "委托日期", "entrust_order", "order_date", "time", {"time_grains": ["day", "week", "month", "quarter", "year"]}),
    ("dim.zj_order_status", "委托状态", "entrust_order", "order_status", "categorical", {"value_index": True}),
    ("dim.zj_is_urgent", "是否加急", "entrust_order", "is_urgent", "boolean", {"value_labels": {"true": "加急", "false": "普通"}}),
    ("dim.zj_signed_date", "合同签订日期", "contract", "signed_date", "time", {"time_grains": ["day", "month", "quarter", "year"]}),
    ("dim.zj_bill_no", "账单编号", "settlement_bill", "bill_no", "categorical", {}),
    ("dim.zj_bill_date", "营收确认日期", "settlement_bill", "bill_date", "time", {"time_grains": ["day", "week", "month", "quarter", "year"]}),
    ("dim.zj_bill_status", "账单状态", "settlement_bill", "bill_status", "categorical", {"value_index": True}),
    ("dim.zj_sample_no", "样品编号", "sample_receive", "sample_no", "categorical", {}),
    ("dim.zj_sample_name", "样品名称", "sample_receive", "sample_name", "categorical", {}),
    ("dim.zj_received_at", "样品接收时间", "sample_receive", "received_at", "time", {"time_grains": ["day", "month", "year"]}),
    ("dim.zj_sample_state", "样品状态", "sample_receive", "sample_state", "categorical", {}),
    ("dim.zj_transfer_at", "样品流转时间", "sample_transfer", "transfer_at", "time", {"time_grains": ["day", "month"]}),
    ("dim.zj_project_no", "测试项目编号", "test_project", "project_no", "categorical", {"value_index": True}),
    ("dim.zj_project_name", "测试项目名称", "test_project", "project_name", "categorical", {"value_index": True}),
    ("dim.zj_project_start", "项目启动日期", "test_project", "start_date", "time", {"time_grains": ["day", "month", "quarter", "year"]}),
    ("dim.zj_project_state", "项目状态", "test_project", "project_state", "categorical", {"value_index": True}),
    ("dim.zj_task_no", "实验任务编号", "lab_task", "task_no", "categorical", {}),
    ("dim.zj_task_created", "任务创建时间", "lab_task", "created_at", "time", {"time_grains": ["day", "month"]}),
    ("dim.zj_task_finished", "任务完成时间", "lab_task", "finished_at", "time", {"time_grains": ["day", "week", "month", "quarter", "year"]}),
    ("dim.zj_task_state", "任务状态", "lab_task", "task_state", "categorical", {"value_index": True}),
    ("dim.zj_first_pass", "是否一次通过", "lab_task", "first_pass", "boolean", {"value_labels": {"true": "一次通过", "false": "未一次通过"}}),
    ("dim.zj_assigned_at", "派工时间", "task_assignment", "assigned_at", "time", {"time_grains": ["day", "month"]}),
    ("dim.zj_result_item", "检测参数", "lab_result", "item_name", "categorical", {"value_index": True}),
    ("dim.zj_result_pass", "检测结果是否合格", "lab_result", "is_pass", "boolean", {"value_labels": {"true": "合格", "false": "不合格"}}),
    ("dim.zj_tested_at", "检测时间", "lab_result", "tested_at", "time", {"time_grains": ["day", "month", "year"]}),
    ("dim.zj_reviewed_at", "复核时间", "result_review", "reviewed_at", "time", {"time_grains": ["day", "month"]}),
    ("dim.zj_report_no", "报告编号", "report_draft", "report_no", "categorical", {}),
    ("dim.zj_report_created", "报告编制时间", "report_draft", "created_at", "time", {"time_grains": ["day", "month"]}),
    ("dim.zj_approved_at", "报告签发时间", "report_approve", "approved_at", "time", {"time_grains": ["day", "month"]}),
    ("dim.zj_report_conclusion", "报告检测结论", "report_approve", "conclusion", "categorical", {"value_index": True}),
    ("dim.zj_delivered_at", "报告交付时间", "report_delivery", "delivered_at", "time", {"time_grains": ["day", "month"]}),
    ("dim.zj_on_time", "是否按时交付", "report_delivery", "on_time", "boolean", {"value_labels": {"true": "按时", "false": "超期"}}),
    ("dim.zj_lab_code", "实验室编码", "department", "lab_code", "categorical", {"value_index": True}),
    ("dim.zj_lab_name", "实验室", "department", "lab_name", "categorical", {"value_index": True}),
    ("dim.zj_staff_no", "员工工号", "employee", "staff_no", "categorical", {"value_index": True}),
    ("dim.zj_staff_name", "员工姓名", "employee", "staff_name", "categorical", {"value_index": True}),
    ("dim.zj_job_title", "员工岗位", "employee", "job_title", "categorical", {"value_index": True}),
    ("dim.zj_skill_level", "技能等级", "employee", "skill_level", "categorical", {"value_index": True}),
    ("dim.zj_work_date", "工作日期", "staff_workhour", "work_date", "time", {"time_grains": ["day", "week", "month", "quarter", "year"]}),
    ("dim.zj_method_name", "标准方法", "test_method", "method_name", "categorical", {"value_index": True}),
    ("dim.zj_oos_no", "异常编号", "oos_record", "oos_no", "categorical", {}),
    ("dim.zj_oos_level", "异常等级", "oos_record", "oos_level", "categorical", {"value_index": True}),
    ("dim.zj_oos_cause", "异常归因", "oos_record", "cause_category", "categorical", {"value_index": True}),
    ("dim.zj_oos_found", "异常发现时间", "oos_record", "found_at", "time", {"time_grains": ["day", "month", "year"]}),
    ("dim.zj_complaint_at", "投诉时间", "quality_complaint", "complaint_at", "time", {"time_grains": ["day", "month"]}),
    ("dim.zj_award_name", "奖项名称", "award_rule", "award_name", "categorical", {"value_index": True}),
    # PG 设备与空间
    ("dim.zj_equip_code", "设备编号", "equipment", "equip_code", "categorical", {"value_index": True}),
    ("dim.zj_equip_name", "设备名称", "equipment", "equip_name", "categorical", {"value_index": True}),
    ("dim.zj_equip_category", "设备类别", "equip_category", "category_name", "categorical", {"value_index": True}),
    ("dim.zj_equip_status", "设备状态", "equipment", "equip_status", "categorical", {"value_index": True}),
    ("dim.zj_eam_lab_code", "设备所属实验室编码", "equipment", "lab_code", "categorical", {"value_index": True}),
    ("dim.zj_eam_lab_name", "设备所属实验室", "equipment", "lab_name", "categorical", {"value_index": True}),
    ("dim.zj_critical_equip", "是否关键设备", "equip_category", "critical_flag", "boolean", {"value_labels": {"true": "关键设备", "false": "一般设备"}}),
    ("dim.zj_space_name", "场地名称", "lab_space", "space_name", "categorical", {"value_index": True}),
    ("dim.zj_shift_date", "排程日期", "equip_schedule", "shift_date", "time", {"time_grains": ["day", "week", "month", "quarter", "year"]}),
    ("dim.zj_power_on_at", "开机时间", "equip_power_log", "power_on_at", "time", {"time_grains": ["day", "month"]}),
    ("dim.zj_run_date", "设备运行日期", "equip_run_log", "run_date", "time", {"time_grains": ["day", "week", "month", "quarter", "year"]}),
    ("dim.zj_run_hours", "单次运行机时", "equip_run_log", "run_hours", "numeric", {}),
    ("dim.zj_alarm_level", "报警级别", "equip_alarm", "alarm_level", "categorical", {"value_labels": {"1": "提示", "2": "警告", "3": "故障"}}),
    ("dim.zj_alarm_at", "报警发生时间", "equip_alarm", "occurred_at", "time", {"time_grains": ["day", "month", "year"]}),
    ("dim.zj_maint_order_no", "维修工单号", "maint_order", "order_no", "categorical", {}),
    ("dim.zj_maint_type", "维修类型", "maint_order", "maint_type", "categorical", {"value_index": True}),
    ("dim.zj_reported_at", "报修时间", "maint_order", "reported_at", "time", {"time_grains": ["day", "month", "year"]}),
    ("dim.zj_downtime_hours", "停机时长", "maint_order", "downtime_hours", "numeric", {}),
    ("dim.zj_calib_date", "校准日期", "calib_record", "calib_date", "time", {"time_grains": ["day", "month", "year"]}),
    ("dim.zj_valid_until", "校准有效期至", "calib_record", "valid_until", "time", {"time_grains": ["day", "month", "year"]}),
    ("dim.zj_calib_result", "校准结论", "calib_record", "calib_result", "categorical", {"value_index": True}),
    ("dim.zj_usage_date", "空间占用日期", "space_usage_log", "usage_date", "time", {"time_grains": ["day", "week", "month", "quarter", "year"]}),
]


def simple(ref, label, ds, agg, expr, tdim, unit, decimals=2, filters=None, tags=None, add="additive", definition=""):
    return {
        "ref": ref, "label": label, "type": "simple",
        "measure": {"dataset": ds, "agg": agg, "expr": expr},
        "filters": filters or [], "time_dimension": tdim, "additivity": add,
        "format": {"unit": unit, "scale": "auto" if unit == "元" else "fixed", "decimals": decimals},
        "owner": "中机实验", "tags": tags or ["中机实验"], "definition_text": definition or label,
    }


def ratio(ref, label, num, den, unit="%", decimals=1, tags=None, definition=""):
    return {
        "ref": ref, "label": label, "type": "ratio", "numerator": num, "denominator": den,
        "additivity": "non_additive", "format": {"unit": unit, "decimals": decimals},
        "owner": "中机实验", "tags": tags or ["中机实验"], "definition_text": definition or f"{num} ÷ {den}",
    }


def build_metrics():
    fin = ["中机实验", "财务口径"]
    ms = [
        simple("metric.zj_revenue", "营业收入", "ds.zj_settlement_bill", "sum", "revenue_amount", "dim.zj_bill_date", "元",
               definition="已确认结算账单的不含税营业收入合计，按营收确认日期统计。"),
        simple("metric.zj_received_amount", "实收金额", "ds.zj_settlement_bill", "sum", "received_amount", "dim.zj_bill_date", "元",
               definition="客户实际到账金额合计。"),
        simple("metric.zj_cost_amount", "检测成本", "ds.zj_settlement_bill", "sum", "cost_amount", "dim.zj_bill_date", "元", tags=fin,
               definition="人工、设备机时、耗材与外协成本合计。"),
        simple("metric.zj_gross_profit", "项目毛利", "ds.zj_settlement_bill", "sum", "revenue_amount - cost_amount", "dim.zj_bill_date", "元", tags=fin,
               definition="不含税营业收入 − 检测成本，口语“挣钱最多/利润最高”即指本指标。"),
        ratio("metric.zj_gross_margin", "毛利率", "metric.zj_gross_profit", "metric.zj_revenue", tags=fin,
              definition="项目毛利 ÷ 营业收入。"),
        simple("metric.zj_order_count", "委托单数", "ds.zj_entrust_order", "count_distinct", "order_id", "dim.zj_order_date", "单", 0,
               filters=[{"ref": "dim.zj_order_status", "op": "!=", "values": ["已取消"]}], add="non_additive"),
        ratio("metric.zj_avg_order_value", "单均委托金额", "metric.zj_revenue", "metric.zj_order_count", unit="元", decimals=0),
        simple("metric.zj_customer_count", "委托客户数", "ds.zj_entrust_order", "count_distinct", "customer_id", "dim.zj_order_date", "家", 0,
               filters=[{"ref": "dim.zj_order_status", "op": "!=", "values": ["已取消"]}], add="non_additive"),
        simple("metric.zj_contract_amount", "合同金额", "ds.zj_contract", "sum", "contract_amount", "dim.zj_signed_date", "元",
               definition="检测合同签订金额合计。"),

        simple("metric.zj_project_count", "测试项目数", "ds.zj_test_project", "count", "project_id", "dim.zj_project_start", "个", 0, add="non_additive"),
        simple("metric.zj_sample_count", "接收样品数", "ds.zj_sample_receive", "count", "sample_id", "dim.zj_received_at", "件", 0),
        simple("metric.zj_task_count", "实验任务数", "ds.zj_lab_task", "count", "task_id", "dim.zj_task_finished", "项", 0,
               filters=[{"ref": "dim.zj_task_state", "op": "in", "values": ["已完成", "已复核"]}]),
        simple("metric.zj_first_pass_task_count", "一次通过任务数", "ds.zj_lab_task", "count", "task_id", "dim.zj_task_finished", "项", 0,
               filters=[{"ref": "dim.zj_task_state", "op": "in", "values": ["已完成", "已复核"]},
                        {"ref": "dim.zj_first_pass", "op": "=", "values": [True]}]),
        ratio("metric.zj_first_pass_rate", "实验一次成功率", "metric.zj_first_pass_task_count", "metric.zj_task_count",
              definition="一次通过的已完成实验任务数 ÷ 已完成实验任务数，也称一次通过率、首检合格率。"),
        simple("metric.zj_result_count", "检测结果项次数", "ds.zj_lab_result", "count", "result_id", "dim.zj_tested_at", "项次", 0),
        simple("metric.zj_pass_result_count", "合格结果项次数", "ds.zj_lab_result", "count", "result_id", "dim.zj_tested_at", "项次", 0,
               filters=[{"ref": "dim.zj_result_pass", "op": "=", "values": [True]}]),
        ratio("metric.zj_result_pass_rate", "检测结果合格率", "metric.zj_pass_result_count", "metric.zj_result_count", decimals=2),
        simple("metric.zj_report_count", "交付报告数", "ds.zj_report_delivery", "count", "delivery_id", "dim.zj_delivered_at", "份", 0),
        simple("metric.zj_on_time_report_count", "按时交付报告数", "ds.zj_report_delivery", "count", "delivery_id", "dim.zj_delivered_at", "份", 0,
               filters=[{"ref": "dim.zj_on_time", "op": "=", "values": [True]}]),
        ratio("metric.zj_report_on_time_rate", "报告按时交付率", "metric.zj_on_time_report_count", "metric.zj_report_count"),

        simple("metric.zj_work_hours", "有效工时", "ds.zj_staff_workhour", "sum", "hours", "dim.zj_work_date", "小时", 1),
        simple("metric.zj_overtime_hours", "加班工时", "ds.zj_staff_workhour", "sum", "overtime_hours", "dim.zj_work_date", "小时", 1),
        simple("metric.zj_lab_staff_count", "实验人员数", "ds.zj_employee", "count_distinct", "staff_no", None, "人", 0,
               filters=[{"ref": "dim.zj_job_title", "op": "in", "values": ["实验员", "高级实验员", "项目负责人"]}],
               add="non_additive"),
        ratio("metric.zj_per_capita_output", "人均产值", "metric.zj_revenue", "metric.zj_lab_staff_count", unit="元", decimals=0,
              definition="统计期营业收入 ÷ 实验与项目人员数。"),
        simple("metric.zj_oos_count", "实验异常数", "ds.zj_oos_record", "count", "oos_id", "dim.zj_oos_found", "起", 0),
        simple("metric.zj_complaint_count", "客户投诉数", "ds.zj_quality_complaint", "count", "complaint_id", "dim.zj_complaint_at", "起", 0),

        simple("metric.zj_run_hours", "设备运行机时", "ds.zj_equip_run_log", "sum", "run_hours", "dim.zj_run_date", "小时", 1),
        simple("metric.zj_available_hours", "设备可用机时", "ds.zj_equip_schedule", "sum", "available_hours", "dim.zj_shift_date", "小时", 1),
        ratio("metric.zj_equip_utilization", "设备开机率", "metric.zj_run_hours", "metric.zj_available_hours", decimals=1,
              definition="设备实际运行机时 ÷ 排程可用机时，也称设备利用率、设备开动率。"),
        simple("metric.zj_equip_task_count", "设备实验任务数", "ds.zj_equip_run_log", "count_distinct", "task_no", "dim.zj_run_date", "项", 0,
               add="non_additive"),
        simple("metric.zj_occupied_sqm_hours", "已占用面积工时", "ds.zj_space_usage_log", "sum", "occupied_sqm_hours", "dim.zj_usage_date", "平方米·小时", 0),
        simple("metric.zj_available_sqm_hours", "可用面积工时", "ds.zj_space_usage_log", "sum", "available_sqm_hours", "dim.zj_usage_date", "平方米·小时", 0),
        ratio("metric.zj_space_utilization", "空间利用率", "metric.zj_occupied_sqm_hours", "metric.zj_available_sqm_hours", decimals=1,
              definition="场地已占用面积工时 ÷ 可用面积工时，口语“空间率/场地占用率”。"),
        simple("metric.zj_equip_alarm_count", "设备报警次数", "ds.zj_equip_alarm", "count", "alarm_id", "dim.zj_alarm_at", "次", 0),
        simple("metric.zj_maint_downtime", "设备故障停机时长", "ds.zj_maint_order", "sum", "downtime_hours", "dim.zj_reported_at", "小时", 1),
        simple("metric.zj_calib_count", "设备校准台次数", "ds.zj_calib_record", "count", "calib_id", "dim.zj_calib_date", "台次", 0),
        simple("metric.zj_calib_pass_count", "校准合格台次数", "ds.zj_calib_record", "count", "calib_id", "dim.zj_calib_date", "台次", 0,
               filters=[{"ref": "dim.zj_calib_result", "op": "=", "values": ["合格"]}]),
        ratio("metric.zj_calib_pass_rate", "设备校准合格率", "metric.zj_calib_pass_count", "metric.zj_calib_count"),
    ]
    return ms


TERMS = [
    # 经营类同义词
    ("营收", "synonym", "metric.zj_revenue"), ("营业额", "synonym", "metric.zj_revenue"),
    ("收入", "synonym", "metric.zj_revenue"), ("产值", "synonym", "metric.zj_revenue"),
    ("营业收入", "synonym", "metric.zj_revenue"), ("进账", "synonym", "metric.zj_received_amount"),
    ("回款", "synonym", "metric.zj_received_amount"), ("挣钱", "synonym", "metric.zj_gross_profit"),
    ("利润", "synonym", "metric.zj_gross_profit"), ("盈利", "synonym", "metric.zj_gross_profit"),
    ("毛利", "synonym", "metric.zj_gross_profit"),
    ("赚了多少", "synonym", "metric.zj_gross_profit"), ("挣钱最多", "synonym", "metric.zj_gross_profit"),
    ("给公司挣钱", "synonym", "metric.zj_gross_profit"), ("为公司挣钱", "synonym", "metric.zj_gross_profit"),
    ("赚钱", "synonym", "metric.zj_gross_profit"), ("最赚钱", "synonym", "metric.zj_gross_profit"),
    ("最挣钱", "synonym", "metric.zj_gross_profit"), ("成本", "synonym", "metric.zj_cost_amount"),
    ("订单数", "synonym", "metric.zj_order_count"), ("委托量", "synonym", "metric.zj_order_count"),
    ("单均", "synonym", "metric.zj_avg_order_value"), ("客单价", "synonym", "metric.zj_avg_order_value"),
    # 实验类同义词
    ("一次成功率", "synonym", "metric.zj_first_pass_rate"), ("一次通过率", "synonym", "metric.zj_first_pass_rate"),
    ("首检合格率", "synonym", "metric.zj_first_pass_rate"), ("实验成功率", "synonym", "metric.zj_first_pass_rate"),
    ("检测成功率", "synonym", "metric.zj_first_pass_rate"), ("合格率", "synonym", "metric.zj_result_pass_rate"),
    ("实验量", "synonym", "metric.zj_task_count"), ("任务量", "synonym", "metric.zj_task_count"),
    ("样品量", "synonym", "metric.zj_sample_count"), ("报告及时率", "synonym", "metric.zj_report_on_time_rate"),
    ("按时交付率", "synonym", "metric.zj_report_on_time_rate"),
    # 人员与质量
    ("工时", "synonym", "metric.zj_work_hours"), ("加班", "synonym", "metric.zj_overtime_hours"),
    ("人均创收", "synonym", "metric.zj_per_capita_output"), ("异常数", "synonym", "metric.zj_oos_count"),
    ("异常", "synonym", "metric.zj_oos_count"),
    ("严重异常", "synonym", "metric.zj_oos_count"), ("主要异常", "synonym", "metric.zj_oos_count"),
    ("偏差数", "synonym", "metric.zj_oos_count"), ("OOS", "synonym", "metric.zj_oos_count"),
    ("投诉", "synonym", "metric.zj_complaint_count"),
    # 设备与空间
    ("开机率", "synonym", "metric.zj_equip_utilization"), ("设备利用率", "synonym", "metric.zj_equip_utilization"),
    ("设备开动率", "synonym", "metric.zj_equip_utilization"), ("机时", "synonym", "metric.zj_run_hours"),
    ("运行时长", "synonym", "metric.zj_run_hours"), ("空间率", "synonym", "metric.zj_space_utilization"),
    ("场地利用率", "synonym", "metric.zj_space_utilization"), ("空间占用率", "synonym", "metric.zj_space_utilization"),
    ("报警次数", "synonym", "metric.zj_equip_alarm_count"), ("故障停机", "synonym", "metric.zj_maint_downtime"),
    ("停机时长", "synonym", "metric.zj_maint_downtime"), ("校准合格率", "synonym", "metric.zj_calib_pass_rate"),
    # 维度与数据集同义词
    ("项目", "synonym", "dim.zj_catalog_name"), ("检测项目", "synonym", "dim.zj_catalog_name"),
    ("试验项目", "synonym", "dim.zj_catalog_name"), ("客户", "synonym", "dim.zj_customer_name"),
    ("委托方", "synonym", "dim.zj_customer_name"), ("行业", "synonym", "dim.zj_industry"),
    ("行业客户", "synonym", "dim.zj_industry"),
    ("实验室", "synonym", "dim.zj_lab_name"), ("实验室", "synonym", "dim.zj_eam_lab_name"),
    ("部门", "synonym", "dim.zj_lab_name"),
    ("实验员", "synonym", "dim.zj_staff_name"), ("检验员", "synonym", "dim.zj_staff_name"),
    ("负责人", "synonym", "dim.zj_staff_name"), ("员工", "synonym", "dim.zj_staff_name"),
    ("工作人员", "synonym", "dim.zj_staff_name"), ("人员", "synonym", "dim.zj_staff_name"),
    ("表彰", "synonym", "metric.zj_first_pass_rate"), ("评优", "synonym", "metric.zj_first_pass_rate"),
    ("质量之星", "synonym", "metric.zj_first_pass_rate"), ("效率之星", "synonym", "metric.zj_work_hours"),
    ("创收之星", "synonym", "metric.zj_gross_profit"), ("技术突破之星", "synonym", "metric.zj_first_pass_rate"),
    ("设备守护之星", "synonym", "metric.zj_equip_utilization"),
    ("设备", "synonym", "dim.zj_equip_name"), ("仪器", "synonym", "dim.zj_equip_name"),
    ("试验机", "synonym", "dim.zj_equip_name"), ("场地", "synonym", "dim.zj_space_name"),
    ("奖项", "synonym", "dim.zj_award_name"), ("委托单", "synonym", "ds.zj_entrust_order"),
    ("账单", "synonym", "ds.zj_settlement_bill"), ("报告", "synonym", "ds.zj_report_draft"),
    # 值别名
    ("新能源电池包", "value_alias", {"dim": "dim.zj_catalog_name", "values": ["新能源电池包振动可靠性试验"]}),
    ("电池包试验", "value_alias", {"dim": "dim.zj_catalog_name", "values": ["新能源电池包振动可靠性试验"]}),
    ("风电齿轮箱", "value_alias", {"dim": "dim.zj_catalog_name", "values": ["风电齿轮箱疲劳寿命测试"]}),
    ("齿轮箱试验", "value_alias", {"dim": "dim.zj_catalog_name", "values": ["风电齿轮箱疲劳寿命测试"]}),
    ("底盘疲劳", "value_alias", {"dim": "dim.zj_catalog_name", "values": ["汽车底盘零部件疲劳试验"]}),
    ("力学室", "value_alias", {"dim": "dim.zj_lab_name", "values": ["力学实验室"]}),
    ("可靠性室", "value_alias", {"dim": "dim.zj_lab_name", "values": ["可靠性实验室"]}),
    ("环境室", "value_alias", {"dim": "dim.zj_lab_name", "values": ["环境实验室"]}),
    ("理化室", "value_alias", {"dim": "dim.zj_lab_name", "values": ["理化实验室"]}),
    ("无损室", "value_alias", {"dim": "dim.zj_lab_name", "values": ["无损检测室"]}),
    ("疲劳机", "value_alias", {"dim": "dim.zj_equip_category", "values": ["疲劳试验机"]}),
    ("振动台", "value_alias", {"dim": "dim.zj_equip_category", "values": ["振动试验台"]}),
    ("环境箱", "value_alias", {"dim": "dim.zj_equip_category", "values": ["环境试验箱"]}),
    ("设备问题", "value_alias", {"dim": "dim.zj_oos_cause", "values": ["设备漂移"]}),
    ("人员问题", "value_alias", {"dim": "dim.zj_oos_cause", "values": ["操作失误"]}),
    ("人为失误", "value_alias", {"dim": "dim.zj_oos_cause", "values": ["操作失误"]}),
    ("严重异常", "value_alias", {"dim": "dim.zj_oos_level", "values": ["严重", "主要"]}),
    # 歧义词
    ("成功率", "ambiguous", ["metric.zj_first_pass_rate", "metric.zj_result_pass_rate"]),
    ("业绩", "ambiguous", ["metric.zj_revenue", "metric.zj_gross_profit"]),
]


GRAPH_DATASETS = [
    ("ds.zj_kg_lab", "图谱·实验室", "ZJLab", ["lab_code"], "一个实验室节点"),
    ("ds.zj_kg_staff", "图谱·实验人员", "ZJStaff", ["staff_no"], "一名员工节点"),
    ("ds.zj_kg_catalog", "图谱·检测项目", "ZJCatalog", ["catalog_code"], "一个检测项目节点"),
    ("ds.zj_kg_equipment", "图谱·设备", "ZJEquipment", ["equip_code"], "一台设备节点"),
    ("ds.zj_kg_project", "图谱·测试项目", "ZJProject", ["project_no"], "一个测试项目节点"),
    ("ds.zj_kg_award", "图谱·表彰维度", "ZJAwardRule", ["award_name"], "一条评优规则节点"),
]

GRAPH_RELATIONSHIPS = [
    ("ds.zj_kg_staff", "ds.zj_kg_lab", "lab_code", "lab_code"),
    ("ds.zj_kg_catalog", "ds.zj_kg_lab", "lab_code", "lab_code"),
    ("ds.zj_kg_equipment", "ds.zj_kg_lab", "lab_code", "lab_code"),
    ("ds.zj_kg_project", "ds.zj_kg_catalog", "catalog_code", "catalog_code"),
    ("ds.zj_kg_project", "ds.zj_kg_staff", "lead_staff_no", "staff_no"),
]


def main():
    datasets = []
    for code, tables in zj.SCHEMA_BY_SOURCE.items():
        ds_code = "zj_lims" if code == "lims" else "zj_eam"
        schema = zj.SCHEMA_NAME[code]
        for t in tables:
            label, pk, grain, tdim, detail = DATASET_META[t["table"]]
            d = {
                "ref": f"ds.zj_{t['table']}", "label": label, "datasource": ds_code,
                "source": {"kind": "table", "schema": schema, "table": t["table"]},
                "primary_key": pk, "grain": grain,
            }
            if tdim:
                d["default_time_dimension"] = tdim
            if detail:
                d["detail_fields"] = detail
            datasets.append(d)
    for ref, label, neo_label, pk, grain in GRAPH_DATASETS:
        datasets.append({
            "ref": ref, "label": label, "datasource": "zj_kg",
            "source": {"kind": "graph_node", "label": neo_label},
            "primary_key": pk, "grain": grain,
        })

    relationships = [
        {"from": f"ds.zj_{a}", "to": f"ds.zj_{b}", "on": [[ca, cb]], "cardinality": "many_to_one"}
        for a, b, ca, cb in RELATIONSHIPS
    ] + [
        {"from": a, "to": b, "on": [[ca, cb]], "cardinality": "many_to_one"}
        for a, b, ca, cb in GRAPH_RELATIONSHIPS
    ]

    dimensions = []
    for ref, label, tbl, expr, ty, extra in DIMENSIONS:
        d = {"ref": ref, "label": label, "dataset": f"ds.zj_{tbl}", "expr": expr, "type": ty}
        d.update(extra)
        dimensions.append(d)

    model = {
        "release": {"version_label": "zhongji-v1", "protocol": "1.0",
                    "notes": "中机实验（第三方检测实验室）演示语义模型：达梦 36 表 + PG 12 表，与 demo/zhongji/acceptance.yaml 配套",
                    "instructions": [
                        "表彰/评优类问题依据《2026年度实验室绩效考核与评优表彰办法》自定五个维度："
                        "质量之星(权重30%, 实验一次成功率≥99%且零主要OOS)、效率之星(25%, 有效工时+加班工时+实验任务数)、"
                        "创收之星(25%, 负责项目毛利)、技术突破之星(10%, 高难度项目一次成功率)、设备守护之星(10%, 设备开机率/校准合格率/停机压降)。"
                        "用户让 AI 自定表彰维度时，dimensions 只能填 [\"dim.zj_lab_name\", \"dim.zj_staff_name\"]"
                        "（不要加工号、岗位等其他维度），metrics 填 [\"metric.zj_first_pass_rate\", \"metric.zj_work_hours\", "
                        "\"metric.zj_overtime_hours\", \"metric.zj_task_count\"]，order_by 按 metric.zj_work_hours 降序，"
                        "limit 为 10，并在 assumptions 中写明五类表彰维度与权重。"
                        "未指明时间时按本年至今统计，time.range 填 {\"type\": \"to_date\", \"unit\": \"year\"}。"
                    ]},
        "datasources": DATASOURCES,
        "datasets": datasets,
        "relationships": relationships,
        "dimensions": dimensions,
        "metrics": build_metrics(),
        "terms": [{"text": t, "kind": k, "target": v} for t, k, v in TERMS],
        "security": {
            "users": [
                {"username": "admin", "display_name": "系统管理员", "roles": ["admin"], "attributes": {}},
                {"username": "lisi", "display_name": "李思 (数据建模师)", "roles": ["modeler"], "attributes": {}},
                {"username": "chen_lab", "display_name": "陈立群 (力学实验室主任)", "roles": ["analyst"], "attributes": {"labs": ["LAB01"]}},
                {"username": "lin_tester", "display_name": "林远航 (实验员)", "roles": ["tester"], "attributes": {"labs": ["*"]}},
            ],
            "datasource_grants": {
                "admin": ["zj_lims", "zj_eam", "zj_kg"],
                "modeler": ["zj_lims", "zj_eam", "zj_kg"],
                "analyst": ["zj_lims", "zj_eam"],
                "tester": ["zj_lims", "zj_eam"],
            },
            "metric_grants": [
                {"role": "analyst", "selector": "*", "effect": "allow"},
                {"role": "tester", "selector": "*", "effect": "allow"},
                {"role": "tester", "selector": "tag:财务口径", "effect": "deny", "note": "实验员不可见项目毛利/成本等财务口径指标"},
            ],
            "row_policies": [
                {"name": "LIMS按实验室隔离", "role": "analyst", "dim_ref": "dim.zj_lab_code", "op": "in",
                 "value_expr": "${user.labs}", "scope": {"datasources": ["zj_lims"]}, "note": "labs 含 * 时不限制"},
                {"name": "设备库按实验室隔离", "role": "analyst", "dim_ref": "dim.zj_eam_lab_code", "op": "in",
                 "value_expr": "${user.labs}", "scope": {"datasources": ["zj_eam"]}, "note": "labs 含 * 时不限制"},
            ],
        },
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(model, f, ensure_ascii=False, indent=2)
    print(f"已生成 {OUT}: {len(DATASOURCES)} 源 / {len(datasets)} 数据集 / {len(relationships)} 关系 / "
          f"{len(dimensions)} 维度 / {len(model['metrics'])} 指标 / {len(model['terms'])} 术语")


if __name__ == "__main__":
    main()
