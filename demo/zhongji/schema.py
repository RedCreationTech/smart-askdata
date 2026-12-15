"""中机实验（第三方检测实验室）48 张表演示模型：达梦 ZHONGJI 36 张 + PostgreSQL zhongji 12 张。

所有表只描述一次方言无关 IR，由 askdata.ddl 编译成达梦 / PG DDL。
问数编译器要求单条指标查询落在同一数据源内，因此经营与实验闭环放在 zj_lims（达梦），
设备与空间闭环放在 zj_eam（PostgreSQL），两库通过 project_no / equip_code / staff_no 逻辑对应，
跨源联合由联邦视图 zj_project_equip_revenue 承担。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "services", "ai"))

from askdata.ddl import ir as ddl_ir  # noqa: E402

DM_SCHEMA = "ZHONGJI"
PG_SCHEMA = "zhongji"

SEED = 20261214
AS_OF = "2026-12-01"
START_DATE = "2023-01-01"
END_DATE = "2026-11-30"

# 故事线锚点：明星检测项目（高营收高毛利）、瓶颈设备、评优人物
STAR_CATALOG_CODES = ["TC004", "TC008", "TC012"]
BOTTLENECK_EQUIP = [f"EQ{i:04d}" for i in range(101, 109)]     # 高频疲劳试验机，开机率 >85%
OLD_EQUIP = [f"EQ{i:04d}" for i in range(1, 11)]               # 老旧设备，开机率 <15%，故障频发
AWARD_STAFF = {
    "quality": "ST0012",      # 质量之星：一次通过率最高、零 OOS
    "efficiency": "ST0025",   # 效率之星：有效工时与完成项目数最多
    "revenue": "ST0008",      # 创收之星：负责项目营收与毛利最高
    "breakthrough": "ST0041", # 技术突破之星：高难度项目一次通过率领先
    "guardian": "ST0066",     # 设备守护之星：维保响应快、负责片区报警少
}


def col(name, type, comment="", **opts):
    return {"name": name, "type": type, "comment": comment, **opts}


def table(name, comment, cols, indexes=None, rows=0):
    return {"table": name, "comment": comment, "cols": cols, "indexes": indexes or [], "rows": rows}


def ir_of(t, schema):
    cols = [{k: v for k, v in c.items()} for c in t["cols"]]
    return ddl_ir.parse({
        "table": t["table"], "schema": schema, "comment": t["comment"],
        "columns": cols, "indexes": t["indexes"],
    })


# ============================================================ 达梦 ZHONGJI（36 张）
LIMS_TABLES = [
    # ---- ① 客户与经营域（8 张）
    table("customer", "客户档案", [
        col("customer_id", "integer", "客户ID", pk=True),
        col("customer_code", "varchar", "客户编码", length=20, unique=True, nullable=False),
        col("customer_name", "varchar", "客户名称", length=100, nullable=False),
        col("industry", "varchar", "所属行业", length=40),
        col("customer_level", "varchar", "客户等级", length=10),
        col("region", "varchar", "所在区域", length=40),
        col("contact_phone", "varchar", "联系电话", length=30),
        col("created_at", "timestamp", "建档时间"),
    ], indexes=[{"columns": ["industry"]}, {"columns": ["customer_level"]}], rows=300),

    table("customer_contact", "客户联系人", [
        col("contact_id", "integer", "联系人ID", pk=True),
        col("customer_id", "integer", "客户ID", nullable=False),
        col("contact_name", "varchar", "联系人姓名", length=40),
        col("duty", "varchar", "职务", length=40),
        col("phone", "varchar", "手机号", length=30),
        col("email", "varchar", "邮箱", length=80),
    ], indexes=[{"columns": ["customer_id"]}], rows=600),

    table("test_catalog", "检测项目目录", [
        col("catalog_id", "integer", "目录ID", pk=True),
        col("catalog_code", "varchar", "项目编码", length=20, unique=True, nullable=False),
        col("catalog_name", "varchar", "检测项目名称", length=80, nullable=False),
        col("category", "varchar", "项目类别", length=40),
        col("unit_price", "decimal", "标准收费单价(元)", precision=12, scale=2),
        col("std_cost", "decimal", "标准成本(元)", precision=12, scale=2),
        col("std_hours", "decimal", "标准工时(小时)", precision=8, scale=2),
        col("difficulty", "varchar", "技术难度", length=10),
        col("method_code", "varchar", "标准方法编码", length=20),
    ], indexes=[{"columns": ["category"]}], rows=90),

    table("entrust_order", "委托单", [
        col("order_id", "bigint", "委托单ID", pk=True),
        col("order_no", "varchar", "委托单号", length=24, unique=True, nullable=False),
        col("customer_id", "integer", "客户ID", nullable=False),
        col("project_no", "varchar", "测试项目编号", length=24, nullable=False),
        col("order_date", "date", "委托日期", nullable=False),
        col("required_finish_date", "date", "要求完成日期"),
        col("order_status", "varchar", "委托状态", length=16),
        col("is_urgent", "boolean", "是否加急"),
        col("sales_staff_no", "varchar", "客户经理工号", length=20),
        col("discount_rate", "decimal", "折扣率", precision=5, scale=2),
    ], indexes=[{"columns": ["project_no"]}, {"columns": ["customer_id"]}, {"columns": ["order_date"]}], rows=36000),

    table("entrust_item", "委托明细", [
        col("item_id", "bigint", "明细ID", pk=True),
        col("order_id", "bigint", "委托单ID", nullable=False),
        col("catalog_id", "integer", "检测项目目录ID", nullable=False),
        col("qty", "integer", "样品数量"),
        col("quoted_price", "decimal", "报价金额(元)", precision=12, scale=2),
        col("std_cost", "decimal", "标准成本(元)", precision=12, scale=2),
    ], indexes=[{"columns": ["order_id"]}, {"columns": ["catalog_id"]}], rows=180000),

    table("quotation", "报价单", [
        col("quote_id", "bigint", "报价ID", pk=True),
        col("quote_no", "varchar", "报价单号", length=24, unique=True, nullable=False),
        col("order_id", "bigint", "委托单ID", nullable=False),
        col("quote_amount", "decimal", "报价总额(元)", precision=14, scale=2),
        col("discount_rate", "decimal", "折扣率", precision=5, scale=2),
        col("quoted_by", "varchar", "报价人工号", length=20),
        col("quoted_at", "timestamp", "报价时间"),
    ], indexes=[{"columns": ["order_id"]}], rows=28800),

    table("contract", "检测合同", [
        col("contract_id", "bigint", "合同ID", pk=True),
        col("contract_no", "varchar", "合同编号", length=24, unique=True, nullable=False),
        col("project_no", "varchar", "测试项目编号", length=24, unique=True, nullable=False),
        col("customer_id", "integer", "客户ID", nullable=False),
        col("contract_amount", "decimal", "合同金额(元)", precision=14, scale=2),
        col("signed_date", "date", "签订日期"),
        col("payment_terms", "varchar", "付款方式", length=40),
    ], indexes=[{"columns": ["customer_id"]}], rows=7200),

    table("settlement_bill", "结算账单", [
        col("bill_id", "bigint", "账单ID", pk=True),
        col("bill_no", "varchar", "账单编号", length=24, unique=True, nullable=False),
        col("order_id", "bigint", "委托单ID", unique=True, nullable=False),
        col("project_no", "varchar", "测试项目编号", length=24, nullable=False),
        col("customer_id", "integer", "客户ID", nullable=False),
        col("bill_date", "date", "营收确认日期", nullable=False),
        col("revenue_amount", "decimal", "不含税营收(元)", precision=14, scale=2),
        col("cost_amount", "decimal", "检测成本(元)", precision=14, scale=2),
        col("received_amount", "decimal", "实收金额(元)", precision=14, scale=2),
        col("bill_status", "varchar", "账单状态", length=16),
    ], indexes=[{"columns": ["project_no"]}, {"columns": ["bill_date"]}, {"columns": ["customer_id"]}], rows=28800),

    # ---- ② 样品与实验域（12 张）
    table("sample_receive", "样品接收", [
        col("sample_id", "bigint", "样品ID", pk=True),
        col("sample_no", "varchar", "样品编号", length=24, unique=True, nullable=False),
        col("order_id", "bigint", "委托单ID", nullable=False),
        col("item_id", "bigint", "委托明细ID", nullable=False),
        col("catalog_id", "integer", "检测项目目录ID", nullable=False),
        col("sample_name", "varchar", "样品名称", length=80),
        col("received_at", "timestamp", "接收时间"),
        col("receiver_no", "varchar", "接收人工号", length=20),
        col("sample_state", "varchar", "样品状态", length=16),
    ], indexes=[{"columns": ["order_id"]}, {"columns": ["catalog_id"]}], rows=180000),

    table("sample_transfer", "样品流转", [
        col("transfer_id", "bigint", "流转ID", pk=True),
        col("sample_no", "varchar", "样品编号", length=24, nullable=False),
        col("from_lab", "varchar", "转出实验室", length=40),
        col("to_lab", "varchar", "转入实验室", length=40),
        col("transfer_at", "timestamp", "流转时间"),
        col("operator_no", "varchar", "操作人工号", length=20),
    ], indexes=[{"columns": ["sample_no"]}], rows=180000),

    table("sample_retention", "留样管理", [
        col("retention_id", "bigint", "留样ID", pk=True),
        col("sample_no", "varchar", "样品编号", length=24, nullable=False),
        col("location", "varchar", "留样位置", length=40),
        col("retain_until", "date", "留样截止日期"),
        col("disposed", "boolean", "是否已处置"),
    ], indexes=[{"columns": ["sample_no"]}], rows=36000),

    table("test_project", "测试项目实例", [
        col("project_id", "bigint", "项目ID", pk=True),
        col("project_no", "varchar", "测试项目编号", length=24, unique=True, nullable=False),
        col("project_name", "varchar", "项目名称", length=100, nullable=False),
        col("catalog_id", "integer", "主检测项目目录ID", nullable=False),
        col("lead_staff_no", "varchar", "项目负责人工号", length=20),
        col("start_date", "date", "启动日期"),
        col("finish_date", "date", "完成日期"),
        col("project_state", "varchar", "项目状态", length=16),
    ], indexes=[{"columns": ["catalog_id"]}, {"columns": ["lead_staff_no"]}], rows=7200),

    table("lab_task", "实验任务", [
        col("task_id", "bigint", "任务ID", pk=True),
        col("task_no", "varchar", "任务编号", length=24, unique=True, nullable=False),
        col("project_no", "varchar", "测试项目编号", length=24, nullable=False),
        col("sample_no", "varchar", "样品编号", length=24, nullable=False),
        col("catalog_id", "integer", "检测项目目录ID", nullable=False),
        col("equip_code", "varchar", "设备编号(对应设备库)", length=20),
        col("assignee_no", "varchar", "实验员工号", length=20),
        col("method_code", "varchar", "标准方法编码", length=20),
        col("task_state", "varchar", "任务状态", length=16),
        col("first_pass", "boolean", "是否一次通过"),
        col("created_at", "timestamp", "创建时间"),
        col("finished_at", "timestamp", "完成时间"),
    ], indexes=[{"columns": ["project_no"]}, {"columns": ["catalog_id"]}, {"columns": ["assignee_no"]},
                {"columns": ["equip_code"]}, {"columns": ["finished_at"]}], rows=400000),

    table("task_assignment", "任务派工", [
        col("assign_id", "bigint", "派工ID", pk=True),
        col("task_id", "bigint", "任务ID", nullable=False),
        col("assignee_no", "varchar", "实验员工号", length=20),
        col("assigned_by", "varchar", "派工人工号", length=20),
        col("assigned_at", "timestamp", "派工时间"),
        col("due_at", "timestamp", "要求完成时间"),
    ], indexes=[{"columns": ["task_id"]}], rows=400000),

    table("raw_record", "实验原始记录", [
        col("record_id", "bigint", "记录ID", pk=True),
        col("task_id", "bigint", "任务ID", unique=True, nullable=False),
        col("equip_code", "varchar", "设备编号", length=20),
        col("env_temp", "decimal", "环境温度(℃)", precision=5, scale=2),
        col("env_humidity", "decimal", "环境湿度(%)", precision=5, scale=2),
        col("recorded_at", "timestamp", "记录时间"),
        col("record_text", "varchar", "过程记录", length=200),
    ], rows=300000),

    table("lab_result", "实验结果明细", [
        col("result_id", "bigint", "结果ID", pk=True),
        col("task_id", "bigint", "任务ID", nullable=False),
        col("item_name", "varchar", "检测参数名称", length=60),
        col("value_num", "decimal", "实测数值", precision=14, scale=4),
        col("spec_low", "decimal", "下限", precision=14, scale=4),
        col("spec_high", "decimal", "上限", precision=14, scale=4),
        col("is_pass", "boolean", "是否合格"),
        col("tested_at", "timestamp", "检测时间"),
    ], indexes=[{"columns": ["task_id"]}, {"columns": ["tested_at"]}, {"columns": ["is_pass"]}], rows=1500000),

    table("result_review", "结果复核", [
        col("review_id", "bigint", "复核ID", pk=True),
        col("task_id", "bigint", "任务ID", unique=True, nullable=False),
        col("reviewer_no", "varchar", "复核人工号", length=20),
        col("review_result", "varchar", "复核结论", length=16),
        col("reviewed_at", "timestamp", "复核时间"),
    ], rows=300000),

    table("report_draft", "报告编制", [
        col("report_id", "bigint", "报告ID", pk=True),
        col("report_no", "varchar", "报告编号", length=24, unique=True, nullable=False),
        col("project_no", "varchar", "测试项目编号", length=24, nullable=False),
        col("editor_no", "varchar", "编制人工号", length=20),
        col("created_at", "timestamp", "编制时间"),
    ], indexes=[{"columns": ["project_no"]}], rows=36000),

    table("report_approve", "报告审批签发", [
        col("approve_id", "bigint", "审批ID", pk=True),
        col("report_no", "varchar", "报告编号", length=24, nullable=False),
        col("approver_no", "varchar", "签发人工号", length=20),
        col("approved_at", "timestamp", "签发时间"),
        col("conclusion", "varchar", "检测结论", length=16),
    ], indexes=[{"columns": ["report_no"]}], rows=36000),

    table("report_delivery", "报告交付", [
        col("delivery_id", "bigint", "交付ID", pk=True),
        col("report_no", "varchar", "报告编号", length=24, nullable=False),
        col("delivered_at", "timestamp", "交付时间"),
        col("on_time", "boolean", "是否按时交付"),
        col("channel", "varchar", "交付方式", length=20),
    ], indexes=[{"columns": ["report_no"]}], rows=36000),

    # ---- ④ 人员与资源域（8 张）
    table("department", "实验室与部门", [
        col("lab_code", "varchar", "部门编码", length=20, pk=True),
        col("lab_name", "varchar", "部门名称", length=60, nullable=False),
        col("manager_no", "varchar", "负责人工号", length=20),
        col("location", "varchar", "所在位置", length=60),
    ], rows=10),

    table("employee", "员工档案", [
        col("staff_no", "varchar", "工号", length=20, pk=True),
        col("staff_name", "varchar", "姓名", length=40, nullable=False),
        col("lab_code", "varchar", "所属部门编码", length=20),
        col("job_title", "varchar", "岗位", length=30),
        col("hire_date", "date", "入职日期"),
        col("skill_level", "varchar", "技能等级", length=16),
        col("mentor_no", "varchar", "带教导师工号", length=20),
    ], indexes=[{"columns": ["lab_code"]}], rows=120),

    table("staff_cert", "人员资质证书", [
        col("cert_id", "bigint", "证书ID", pk=True),
        col("staff_no", "varchar", "工号", length=20, nullable=False),
        col("cert_type", "varchar", "资质类型", length=40),
        col("issued_at", "date", "发证日期"),
        col("valid_until", "date", "有效期至"),
    ], indexes=[{"columns": ["staff_no"]}], rows=360),

    table("staff_workhour", "人员工时", [
        col("wh_id", "bigint", "工时ID", pk=True),
        col("staff_no", "varchar", "工号", length=20, nullable=False),
        col("work_date", "date", "工作日期", nullable=False),
        col("project_no", "varchar", "测试项目编号", length=24),
        col("hours", "decimal", "有效工时", precision=6, scale=2),
        col("overtime_hours", "decimal", "加班工时", precision=6, scale=2),
    ], indexes=[{"columns": ["staff_no"]}, {"columns": ["work_date"]}], rows=120000),

    table("test_method", "标准方法", [
        col("method_code", "varchar", "方法编码", length=20, pk=True),
        col("method_name", "varchar", "方法名称", length=100),
        col("category", "varchar", "方法类别", length=40),
        col("current_version", "varchar", "现行版本", length=10),
    ], rows=100),

    table("method_version", "方法版本", [
        col("mv_id", "bigint", "版本ID", pk=True),
        col("method_code", "varchar", "方法编码", length=20, nullable=False),
        col("version", "varchar", "版本号", length=10),
        col("effective_date", "date", "生效日期"),
        col("approved_by", "varchar", "批准人工号", length=20),
    ], indexes=[{"columns": ["method_code"]}], rows=240),

    table("reagent_lot", "试剂耗材批号", [
        col("reagent_id", "bigint", "试剂ID", pk=True),
        col("reagent_name", "varchar", "试剂耗材名称", length=80),
        col("lot_no", "varchar", "批号", length=30, unique=True),
        col("expiry_date", "date", "有效期至"),
        col("unit_cost", "decimal", "单位成本(元)", precision=12, scale=2),
    ], rows=600),

    table("consumable_usage", "耗材领用", [
        col("usage_id", "bigint", "领用ID", pk=True),
        col("task_id", "bigint", "任务ID", nullable=False),
        col("reagent_id", "bigint", "试剂ID", nullable=False),
        col("qty", "decimal", "领用数量", precision=10, scale=2),
        col("used_at", "timestamp", "领用时间"),
        col("staff_no", "varchar", "领用人工号", length=20),
    ], indexes=[{"columns": ["task_id"]}, {"columns": ["reagent_id"]}], rows=72000),

    # ---- ⑤ 质量与知识域（8 张）
    table("oos_record", "实验异常OOS", [
        col("oos_id", "bigint", "异常ID", pk=True),
        col("oos_no", "varchar", "异常编号", length=24, unique=True, nullable=False),
        col("task_id", "bigint", "任务ID", nullable=False),
        col("equip_code", "varchar", "设备编号", length=20),
        col("assignee_no", "varchar", "实验员工号", length=20),
        col("oos_level", "varchar", "异常等级", length=16),
        col("cause_category", "varchar", "归因类别", length=40),
        col("found_at", "timestamp", "发现时间"),
        col("closed_at", "timestamp", "关闭时间"),
    ], indexes=[{"columns": ["task_id"]}, {"columns": ["assignee_no"]}, {"columns": ["found_at"]}], rows=8000),

    table("quality_complaint", "客户投诉", [
        col("complaint_id", "bigint", "投诉ID", pk=True),
        col("order_no", "varchar", "委托单号", length=24, nullable=False),
        col("complaint_type", "varchar", "投诉类型", length=40),
        col("complaint_at", "timestamp", "投诉时间"),
        col("resolved", "boolean", "是否已解决"),
    ], indexes=[{"columns": ["order_no"]}], rows=360),

    table("internal_audit", "内部审核", [
        col("audit_id", "bigint", "审核ID", pk=True),
        col("audit_no", "varchar", "审核编号", length=24, unique=True),
        col("lab_code", "varchar", "受审部门编码", length=20),
        col("audit_date", "date", "审核日期"),
        col("finding_count", "integer", "不符合项数量"),
        col("auditor_no", "varchar", "审核员", length=20),
    ], indexes=[{"columns": ["lab_code"]}], rows=240),

    table("capa_action", "纠正预防措施", [
        col("capa_id", "bigint", "措施ID", pk=True),
        col("audit_id", "bigint", "审核ID", nullable=False),
        col("action_desc", "varchar", "措施描述", length=200),
        col("owner_no", "varchar", "责任人工号", length=20),
        col("due_date", "date", "要求完成日期"),
        col("capa_state", "varchar", "措施状态", length=16),
    ], indexes=[{"columns": ["audit_id"]}], rows=480),

    table("kb_sop_doc", "SOP文档登记", [
        col("doc_id", "bigint", "文档ID", pk=True),
        col("doc_code", "varchar", "文档编号", length=30, unique=True),
        col("doc_title", "varchar", "文档标题", length=120),
        col("equip_category", "varchar", "适用设备类别", length=40),
        col("version", "varchar", "版本", length=10),
        col("effective_date", "date", "生效日期"),
    ], rows=120),

    table("kb_standard_doc", "标准规范登记", [
        col("std_id", "bigint", "标准ID", pk=True),
        col("method_code", "varchar", "方法编码", length=20, unique=True),
        col("std_code", "varchar", "标准号", length=40),
        col("std_name", "varchar", "标准名称", length=120),
        col("publish_year", "integer", "发布年份"),
    ], rows=200),

    table("metric_dict", "指标口径字典", [
        col("metric_code", "varchar", "指标编码", length=40, pk=True),
        col("metric_name", "varchar", "指标名称", length=60),
        col("formula_text", "varchar", "计算口径", length=200),
        col("owner_dept", "varchar", "归口部门", length=40),
        col("updated_at", "date", "更新日期"),
    ], rows=5),

    table("award_rule", "评优表彰规则", [
        col("rule_id", "integer", "规则ID", pk=True),
        col("award_name", "varchar", "奖项名称", length=40),
        col("dimension_desc", "varchar", "评选维度说明", length=200),
        col("weight", "decimal", "权重", precision=5, scale=2),
        col("award_year", "integer", "评选年度"),
    ], rows=5),
]

# ============================================================ PostgreSQL zhongji（12 张）
EAM_TABLES = [
    table("equip_category", "设备类别", [
        col("category_id", "integer", "类别ID", pk=True),
        col("category_name", "varchar", "类别名称", length=40, nullable=False),
        col("critical_flag", "boolean", "是否关键设备"),
    ], rows=8),

    table("equipment", "设备台账", [
        col("equip_id", "integer", "设备ID", pk=True),
        col("equip_code", "varchar", "设备编号", length=20, unique=True, nullable=False),
        col("equip_name", "varchar", "设备名称", length=80, nullable=False),
        col("category_id", "integer", "类别ID", nullable=False),
        col("lab_code", "varchar", "所属实验室编码", length=20),
        col("lab_name", "varchar", "所属实验室", length=60),
        col("space_code", "varchar", "所在场地编码", length=20),
        col("model", "varchar", "规格型号", length=60),
        col("vendor", "varchar", "制造厂商", length=80),
        col("purchase_date", "date", "购置日期"),
        col("asset_value", "decimal", "资产原值(元)", precision=14, scale=2),
        col("equip_status", "varchar", "设备状态", length=16),
        col("rated_hours_per_day", "decimal", "额定日可用工时", precision=5, scale=2),
    ], indexes=[{"columns": ["category_id"]}, {"columns": ["lab_code"]}, {"columns": ["space_code"]}], rows=200),

    table("lab_space", "实验室与场地空间", [
        col("space_code", "varchar", "场地编码", length=20, pk=True),
        col("space_name", "varchar", "场地名称", length=60, nullable=False),
        col("lab_code", "varchar", "所属实验室编码", length=20),
        col("lab_name", "varchar", "所属实验室", length=60),
        col("area_sqm", "decimal", "面积(平方米)", precision=10, scale=2),
        col("capacity_units", "integer", "可容纳工位数"),
    ], rows=20),

    table("equip_booking", "设备预约", [
        col("booking_id", "bigint", "预约ID", pk=True),
        col("equip_code", "varchar", "设备编号", length=20, nullable=False),
        col("project_no", "varchar", "测试项目编号", length=24),
        col("booker_no", "varchar", "预约人工号", length=20),
        col("start_at", "timestamp", "预约开始时间"),
        col("end_at", "timestamp", "预约结束时间"),
        col("booking_status", "varchar", "预约状态", length=16),
    ], indexes=[{"columns": ["equip_code"]}, {"columns": ["project_no"]}], rows=72000),

    table("equip_schedule", "设备排程", [
        col("schedule_id", "bigint", "排程ID", pk=True),
        col("equip_code", "varchar", "设备编号", length=20, nullable=False),
        col("shift_date", "date", "排程日期", nullable=False),
        col("shift_type", "varchar", "班次", length=16),
        col("operator_no", "varchar", "值班人工号", length=20),
        col("available_hours", "decimal", "可用机时(小时)", precision=6, scale=2),
    ], indexes=[{"columns": ["equip_code"]}, {"columns": ["shift_date"]}], rows=200000),

    table("equip_power_log", "设备开关机日志", [
        col("power_id", "bigint", "开关机ID", pk=True),
        col("equip_code", "varchar", "设备编号", length=20, nullable=False),
        col("power_on_at", "timestamp", "开机时间"),
        col("power_off_at", "timestamp", "关机时间"),
        col("operator_no", "varchar", "操作人工号", length=20),
    ], indexes=[{"columns": ["equip_code"]}, {"columns": ["power_on_at"]}], rows=300000),

    table("equip_run_log", "设备运行机时日志", [
        col("run_id", "bigint", "运行ID", pk=True),
        col("equip_code", "varchar", "设备编号", length=20, nullable=False),
        col("project_no", "varchar", "测试项目编号", length=24),
        col("task_no", "varchar", "任务编号", length=24),
        col("run_date", "date", "运行日期", nullable=False),
        col("run_hours", "decimal", "实际运行机时", precision=6, scale=2),
        col("idle_hours", "decimal", "待机机时", precision=6, scale=2),
        col("load_rate", "decimal", "负载率", precision=5, scale=2),
    ], indexes=[{"columns": ["equip_code"]}, {"columns": ["run_date"]}, {"columns": ["project_no"]}], rows=990000),

    table("equip_status_log", "设备状态变更", [
        col("status_id", "bigint", "变更ID", pk=True),
        col("equip_code", "varchar", "设备编号", length=20, nullable=False),
        col("from_status", "varchar", "原状态", length=16),
        col("to_status", "varchar", "新状态", length=16),
        col("changed_at", "timestamp", "变更时间"),
        col("reason_text", "varchar", "变更原因", length=120),
    ], indexes=[{"columns": ["equip_code"]}], rows=2400),

    table("equip_alarm", "设备故障报警", [
        col("alarm_id", "bigint", "报警ID", pk=True),
        col("equip_code", "varchar", "设备编号", length=20, nullable=False),
        col("alarm_level", "smallint", "报警级别(1提示2警告3故障)"),
        col("alarm_text", "varchar", "报警内容", length=160),
        col("occurred_at", "timestamp", "发生时间"),
        col("ack_by", "varchar", "确认人工号", length=20),
    ], indexes=[{"columns": ["equip_code"]}, {"columns": ["occurred_at"]}], rows=4800),

    table("maint_order", "设备维修工单", [
        col("order_no", "varchar", "维修工单号", length=24, pk=True),
        col("equip_code", "varchar", "设备编号", length=20, nullable=False),
        col("maint_type", "varchar", "维修类型", length=16),
        col("reported_at", "timestamp", "报修时间"),
        col("closed_at", "timestamp", "关闭时间"),
        col("downtime_hours", "decimal", "停机时长(小时)", precision=8, scale=2),
        col("cost_amount", "decimal", "维修费用(元)", precision=12, scale=2),
        col("repairer_no", "varchar", "维修负责人工号", length=20),
    ], indexes=[{"columns": ["equip_code"]}, {"columns": ["reported_at"]}], rows=3600),

    table("calib_record", "设备计量校准", [
        col("calib_id", "bigint", "校准ID", pk=True),
        col("equip_code", "varchar", "设备编号", length=20, nullable=False),
        col("calib_date", "date", "校准日期"),
        col("valid_until", "date", "有效期至"),
        col("calib_org", "varchar", "校准机构", length=60),
        col("calib_result", "varchar", "校准结论", length=16),
        col("certificate_no", "varchar", "证书编号", length=40, unique=True),
    ], indexes=[{"columns": ["equip_code"]}, {"columns": ["valid_until"]}], rows=1200),

    table("space_usage_log", "场地空间占用日志", [
        col("usage_id", "bigint", "占用ID", pk=True),
        col("space_code", "varchar", "场地编码", length=20, nullable=False),
        col("equip_code", "varchar", "设备编号", length=20, nullable=False),
        col("usage_date", "date", "占用日期", nullable=False),
        col("occupied_sqm_hours", "decimal", "已占用面积工时", precision=12, scale=2),
        col("available_sqm_hours", "decimal", "可用面积工时", precision=12, scale=2),
    ], indexes=[{"columns": ["space_code"]}, {"columns": ["equip_code"]}, {"columns": ["usage_date"]}], rows=6000),
]

SCHEMA_BY_SOURCE = {"lims": LIMS_TABLES, "eam": EAM_TABLES}
SCHEMA_NAME = {"lims": DM_SCHEMA, "eam": PG_SCHEMA}

if __name__ == "__main__":
    assert len(LIMS_TABLES) == 36, len(LIMS_TABLES)
    assert len(EAM_TABLES) == 12, len(EAM_TABLES)
    for code, tables in SCHEMA_BY_SOURCE.items():
        for t in tables:
            ir_of(t, SCHEMA_NAME[code])
        print(f"{code}: {len(tables)} 张表, 目标 {sum(t['rows'] for t in tables):,} 行")
