#!/usr/bin/env python3
"""异构数据源靶实例的模拟数据 (智治引擎 指标1 / 3 / 4 验收)。

    services/ai/.venv/bin/python demo/generate_sources.py                 # 五个方言库 + SQLite 全部灌数
    services/ai/.venv/bin/python demo/generate_sources.py --only lims,srm # 只灌指定库
    services/ai/.venv/bin/python demo/generate_sources.py --force         # 先删表再建 (可重复得到同一份数据)

容器由 tools/local/up.sh 启动 (或 docker compose -f tools/local/zz-test.yml up -d)。

两件事同时做成:
  1. 每个库 10+ 张表, 掺有空值 / 中文 / 引号与百分号等特殊字符, 供 指标1 的元数据采集与数据预览抽查;
  2. 建表语句不手写 —— 每张表只描述一次方言无关 IR, 由 askdata.ddl.compile 生成各方言 DDL 后真实执行,
     所以本脚本跑通本身就是 指标3 方言正确性的一次实测 (SQLite 例外, 它是 1-D2 的第 6 种源)。

跨源可关联: batch_no / product_id / line_id / material_code / supplier_code / equip_code 沿用
demo/generate.py 的编码口径 (批号 B{yymm}{line}{seq}、订单 SO{yymmdd}{id:06d}), 指标4 的跨源视图据此拼接。
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import decimal
import os
import random
import re
import sqlite3
import subprocess
import sys

SEED = 20260923
AS_OF = dt.date(2026, 9, 23)                 # 与 demo/generate.py 的验收基准日一致
START = dt.date(2025, 1, 1)
END = dt.date(2026, 9, 22)
R = random.Random(SEED)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "services", "ai"))

from askdata.ddl import apply as ddl_apply                    # noqa: E402
from askdata.ddl import compile as dd                         # noqa: E402
from askdata.ddl import ir as ddl_ir                          # noqa: E402

PW = os.environ.get("ZZ_PASSWORD", "zztest1234")
DB = os.environ.get("ZZ_DB", "zz")

# ---------------------------------------------------------------- 数据源 (端口与 tools/local/env.sh 默认值一致)
SOURCES = {
    "eam":   {"label": "设备与能源", "type": "postgresql", "host": "127.0.0.1",
              "port": int(os.environ.get("ZZ_PG_PORT", 15432)), "database": DB, "user": DB, "password": PW},
    "wms":   {"label": "仓储物流", "type": "mysql", "host": "127.0.0.1",
              "port": int(os.environ.get("ZZ_MYSQL_PORT", 13306)), "database": DB, "user": "root", "password": PW},
    "lims":  {"label": "检验实验室", "type": "dameng", "host": "127.0.0.1",
              "port": int(os.environ.get("ZZ_DM_PORT", 15236)), "database": "SYSDBA", "user": "SYSDBA", "password": PW},
    # 金仓: initdb 出的超级用户角色名是大写 SYSTEM, 角色名匹配区分大小写 (小写 system 直接认证失败);
    #       库名用独立的 zz, 不碰实例自带的 SECURITY/TEST。
    "srm":   {"label": "供应商与采购", "type": "kingbase", "host": "127.0.0.1",
              "port": int(os.environ.get("ZZ_KES_PORT", 25432)), "database": DB,
              "user": "SYSTEM", "password": os.environ.get("ZZ_KES_PASSWORD", PW)},
    "trace": {"label": "质量追溯图谱", "type": "neo4j", "host": "127.0.0.1",
              "port": int(os.environ.get("ZZ_NEO4J_PORT", 17687)), "user": "neo4j", "password": PW},
}
SQLITE_FILE = os.environ.get("ZZ_SQLITE_FILE") or os.path.join(ROOT, "tools", "local", ".run", "zz-sqlite.db")

# ---------------------------------------------------------------- 共享主数据 (五个库引用同一批实体)
LINES = [(i, f"{i}号线", ["固体制剂一车间", "固体制剂二车间", "无菌车间", "外包车间"][(i - 1) % 4])
         for i in range(1, 9)]
PRODUCTS = [(i, n, d) for i, (n, d) in enumerate(
    [("阿莫西林颗粒", "颗粒剂"), ("布洛芬缓释胶囊", "胶囊剂"), ("维生素C片", "片剂"), ("注射用头孢曲松钠", "粉针剂"),
     ("复方氨基酸注射液", "注射液"), ("糠酸莫米松乳膏", "软膏剂"), ("蒙脱石散", "散剂"), ("盐酸氨溴索口服溶液", "口服液"),
     ("硝苯地平控释片", "片剂"), ("阿托伐他汀钙片", "片剂"), ("甲钴胺片", "片剂"), ("泮托拉唑钠肠溶胶囊", "胶囊剂"),
     ("葡萄糖注射液", "注射液"), ("氯化钠注射液", "注射液"), ("布地奈德吸入剂", "气雾剂"), ("硫酸沙丁胺醇片", "片剂"),
     ("双氯芬酸钠凝胶", "软膏剂"), ("复方消化酶胶囊", "胶囊剂"), ("铝碳酸镁咀嚼片", "片剂"), ("富马酸喹硫平片", "片剂"),
     ("磷酸奥司他韦胶囊", "胶囊剂"), ("瑞舒伐他汀钙片", "片剂"), ("依帕司他片", "片剂"), ("盐酸曲美他嗪片", "片剂")], start=1)]
SUPPLIERS = [(i, f"SUP{i:04d}", n) for i, n in enumerate(
    ["华峰原料药有限公司", "康元辅料厂", "正泰包装材料有限公司", "明德玻璃制品", "远东化工试剂", "新洲药用包装",
     "百洋物流设备", "恒信电子仪表", "天诚洁净工程", "南方不锈钢", "嘉越油墨", "德胜胶带",
     "宏基机械", "润土辅料", "赛福过滤器材", "金舟塑胶"], start=1)]
MATERIALS = [(i, f"MAT{i:05d}", n) for i, n in enumerate(
    ["阿莫西林三水酸粉", "布洛芬原料药", "微晶纤维素", "羟丙甲纤维素", "硬脂酸镁", "二氧化硅", "包衣预混剂",
     "低密度聚乙烯瓶", "丁基胶塞", "铝塑复合膜", "管制注射剂瓶", "溴化丁基胶塞", "不锈钢针管", "输液袋膜",
     "纯化水添加剂", "乙醇(药用)", "聚维酮K30", "交联聚维酮", "滑石粉", "柠檬酸"], start=1)]
EQUIPS = [(i, f"EQ{i:04d}", n, LINES[(i - 1) % 8][0]) for i, n in enumerate(
    ["湿法制粒机", "沸腾干燥机", "高效混合机", "压片机", "包衣机", "胶囊充填机", "铝塑包装机", "装盒机",
     "旋盖贴标一体机", "隧道灭菌烘箱", "冻干机", "灌装封口机", "灯检机", "码垛机器人", "在线颗粒度仪",
     "近红外分析仪", "恒温恒湿空调机组", "纯化水制备系统", "注射用水系统", "压缩空气站"], start=1)]

# 特殊字符样例: 指标1-C 要求 "空值/中文/特殊字符显示正常"
ODD_TEXTS = ["正常描述", "含单引号'与双引号\"各一处", "百分号 100% 与 下划线 _x_", "中文·间隔号《书名号》",
             "分号结尾; 句末", None, "空格  连  字符", "带圈数字 ①②③"]


def odd(i):
    return ODD_TEXTS[i % len(ODD_TEXTS)]


def money(x):
    return decimal.Decimal(str(x)).quantize(decimal.Decimal("0.01"), rounding=decimal.ROUND_HALF_UP)


def daterange(a=START, b=END):
    d = a
    while d <= b:
        yield d
        d += dt.timedelta(days=1)


def rand_date(a=START, b=END):
    return a + dt.timedelta(days=R.randint(0, (b - a).days))


def rand_ts(a=START, b=END):
    d = rand_date(a, b)
    return dt.datetime(d.year, d.month, d.day, R.randint(0, 23), R.randint(0, 59), R.randint(0, 59))


def q3(v):
    return decimal.Decimal(R.randint(1000, 999999)) / 1000


BATCHES = []
_SEQ = {}                                     # (年月, 线别) -> 流水号: 批号格式 B{yymm}{line}{seq:03d} 只到月,
for _d in daterange():                        # 随机流水号会让同月同线的不同日期撞号, 跨源关联出现重复主键候选
    if R.random() > 0.35:
        continue
    for _line_id, _, _ in LINES:
        if R.random() > 0.25:
            continue
        _key = (f"{_d:%y%m}", _line_id)
        _SEQ[_key] = _SEQ.get(_key, 0) + 1
        BATCHES.append((f"B{_key[0]}{_line_id}{_SEQ[_key]:03d}", R.choice(PRODUCTS)[0], _line_id, _d))
BATCHES = BATCHES[:600]
assert len({b[0] for b in BATCHES}) == len(BATCHES), "批号必须全局唯一, 跨源关联才立得住"


# ---------------------------------------------------------------- 表定义 (IR 描述 + 每列取值器)
def col(name, type, gen=None, **opts):
    return {"name": name, "type": type, "gen": gen, "opts": opts}


def table(name, comment, cols, indexes=None, rows=200):
    return {"table": name, "comment": comment, "cols": cols, "indexes": indexes or [], "rows": rows}


def ir_of(t):
    cols = [{"name": c["name"], "type": c["type"], **c["opts"]} for c in t["cols"]]
    return ddl_ir.parse({"table": t["table"], "comment": t["comment"], "columns": cols, "indexes": t["indexes"]})


EAM = [  # 设备与能源管理 → PostgreSQL
    table("equip_category", "设备类别", [
        col("category_id", "integer", pk=True, autoincrement=True),
        col("category_name", "varchar", length=40, nullable=False,
            gen=lambda i, t: ["制粒干燥", "压片", "包装", "灭菌灌装", "检测仪表", "公用工程"][i % 6]),
        col("critical_flag", "boolean", gen=lambda i, t: i % 3 == 0),
        col("remark", "varchar", length=200, gen=lambda i, t: odd(i))], rows=6),
    table("equipment", "设备台账", [
        col("equip_code", "varchar", length=20, pk=True, gen=lambda i, t: EQUIPS[i % len(EQUIPS)][1]),
        col("equip_name", "varchar", length=60, nullable=False, gen=lambda i, t: EQUIPS[i % len(EQUIPS)][2]),
        col("line_id", "integer", nullable=False, gen=lambda i, t: EQUIPS[i % len(EQUIPS)][3]),
        col("category_id", "integer", nullable=False, gen=lambda i, t: i % 6 + 1),
        col("model", "varchar", length=40, gen=lambda i, t: f"Model-{100 + i * 7 % 900}"),
        col("vendor", "varchar", length=60, gen=lambda i, t: SUPPLIERS[i % len(SUPPLIERS)][2]),
        col("purchase_date", "date", gen=lambda i, t: rand_date(dt.date(2018, 1, 1), dt.date(2025, 6, 30))),
        col("asset_value", "decimal", precision=14, scale=2, gen=lambda i, t: money(R.randint(8, 900) * 10000)),
        col("status", "varchar", length=16, gen=lambda i, t: ["运行", "备用", "维修中", "停用"][i % 4]),
        col("commission_note", "text", gen=lambda i, t: odd(i))],
        indexes=[{"columns": ["line_id"]}, {"columns": ["status"]}], rows=20),
    table("line_equip_bind", "产线设备绑定", [
        col("bind_id", "integer", pk=True, autoincrement=True),
        col("line_id", "integer", nullable=False, gen=lambda i, t: LINES[i % len(LINES)][0]),
        col("equip_code", "varchar", length=20, nullable=False, gen=lambda i, t: EQUIPS[i % len(EQUIPS)][1]),
        col("bind_from", "date", gen=lambda i, t: rand_date()),
        col("bind_to", "date", gen=lambda i, t: None if i % 5 else rand_date())], rows=40),
    table("maint_plan", "保养计划", [
        col("plan_id", "integer", pk=True, autoincrement=True),
        col("equip_code", "varchar", length=20, nullable=False, gen=lambda i, t: EQUIPS[i % len(EQUIPS)][1]),
        col("plan_name", "varchar", length=60, gen=lambda i, t: ["日常点检", "一级保养", "二级保养", "年度校准"][i % 4]),
        col("cycle_days", "integer", gen=lambda i, t: [7, 30, 90, 365][i % 4]),
        col("next_due", "date", gen=lambda i, t: rand_date(AS_OF, AS_OF + dt.timedelta(days=120))),
        col("enabled", "boolean", gen=lambda i, t: i % 7 != 0)], rows=60),
    table("maint_order", "维修工单", [
        col("order_no", "varchar", length=20, pk=True, gen=lambda i, t: f"MO{rand_date():%y%m%d}{i:05d}"),
        col("equip_code", "varchar", length=20, nullable=False, gen=lambda i, t: EQUIPS[i % len(EQUIPS)][1]),
        col("fault_desc", "text", gen=lambda i, t: odd(i) or "设备异响, 需检查轴承"),
        col("reported_at", "timestamp", gen=lambda i, t: rand_ts()),
        col("closed_at", "timestamp", gen=lambda i, t: None if i % 9 == 0 else rand_ts()),
        col("downtime_hours", "decimal", precision=8, scale=2, gen=lambda i, t: money(R.randint(1, 60) / 2)),
        col("cost", "decimal", precision=12, scale=2, gen=lambda i, t: None if i % 11 else money(R.randint(200, 50000))),
        col("maint_type", "varchar", length=16, gen=lambda i, t: ["故障维修", "预防保养", "改造"][i % 3])],
        indexes=[{"columns": ["equip_code"]}], rows=300),
    table("maint_order_item", "维修工单明细", [
        col("item_id", "integer", pk=True, autoincrement=True),
        col("order_no", "varchar", length=20, nullable=False, gen=lambda i, t: f"MO{i % 300 + 1:05d}"),
        col("part_code", "varchar", length=20, gen=lambda i, t: f"SP{i % 80 + 1:04d}"),
        col("qty", "decimal", precision=10, scale=2, gen=lambda i, t: money(R.randint(1, 8))),
        col("labor_hours", "decimal", precision=8, scale=2, gen=lambda i, t: money(R.randint(1, 20) / 2))], rows=600),
    table("spare_part", "备件主数据", [
        col("part_code", "varchar", length=20, pk=True, gen=lambda i, t: f"SP{i:04d}"),
        col("part_name", "varchar", length=60, gen=lambda i, t: ["密封圈", "轴承", "传送带", "刀片", "滤袋",
                                                                 "O型圈", "伺服电机", "接近开关"][i % 8]),
        col("spec", "varchar", length=40, gen=lambda i, t: odd(i)),
        col("unit", "varchar", length=8, gen=lambda i, t: ["个", "套", "米", "kg"][i % 4]),
        col("safety_stock", "integer", gen=lambda i, t: 2 + i % 48)], rows=80),
    table("stock_ledger", "备件出入库流水", [
        col("ledger_id", "bigint", pk=True, autoincrement=True),
        col("part_code", "varchar", length=20, nullable=False, gen=lambda i, t: f"SP{i % 80 + 1:04d}"),
        col("biz_type", "varchar", length=8, gen=lambda i, t: ["入库", "领用", "报废"][i % 3]),
        col("qty", "decimal", precision=12, scale=2, gen=lambda i, t: money(R.randint(1, 20))),
        col("occurred_at", "timestamp", gen=lambda i, t: rand_ts()),
        col("ref_order_no", "varchar", length=20, gen=lambda i, t: None if i % 6 else f"MO{i % 300 + 1:05d}")],
        indexes=[{"columns": ["part_code", "occurred_at"]}], rows=800),
    table("calib_record", "计量校准记录", [
        col("calib_id", "integer", pk=True, autoincrement=True),
        col("equip_code", "varchar", length=20, nullable=False, gen=lambda i, t: EQUIPS[i % len(EQUIPS)][1]),
        col("calib_org", "varchar", length=60, gen=lambda i, t: ["省计量院", "市计量测试所", "第三方校准公司"][i % 3]),
        col("calib_date", "date", gen=lambda i, t: rand_date()),
        col("valid_until", "date", gen=lambda i, t: rand_date(AS_OF, AS_OF + dt.timedelta(days=400))),
        col("result", "varchar", length=8, gen=lambda i, t: ["合格", "合格", "合格", "限用"][i % 4]),
        col("certificate_no", "varchar", length=40, unique=True, gen=lambda i, t: f"JL{2026}{i:06d}")], rows=120),
    table("energy_meter", "能源计量表", [
        col("meter_id", "integer", pk=True, autoincrement=True),
        col("meter_code", "varchar", length=20, unique=True, gen=lambda i, t: f"EM{i:03d}"),
        col("line_id", "integer", gen=lambda i, t: LINES[i % len(LINES)][0]),
        col("energy_type", "varchar", length=12, gen=lambda i, t: ["电", "蒸汽", "纯化水", "压缩空气"][i % 4]),
        col("installed_at", "timestamp", gen=lambda i, t: rand_ts(dt.date(2019, 1, 1), dt.date(2025, 12, 31))),
        col("online", "boolean", gen=lambda i, t: i % 13 != 0)], rows=30),
    table("energy_reading", "能源读数", [
        col("reading_id", "bigint", pk=True, autoincrement=True),
        col("meter_id", "integer", nullable=False, gen=lambda i, t: i % 30 + 1),
        col("read_at", "timestamp", nullable=False, gen=lambda i, t: rand_ts()),
        col("value", "decimal", precision=14, scale=3, gen=lambda i, t: q3(i)),
        col("quality", "varchar", length=8, gen=lambda i, t: ["正常", "正常", "补采", "异常"][i % 4])],
        indexes=[{"columns": ["meter_id", "read_at"]}], rows=1200),
    table("alarm_event", "设备报警事件", [
        col("alarm_id", "bigint", pk=True, autoincrement=True),
        col("equip_code", "varchar", length=20, nullable=False, gen=lambda i, t: EQUIPS[i % len(EQUIPS)][1]),
        col("alarm_level", "smallint", gen=lambda i, t: [1, 2, 3][i % 3]),
        col("alarm_text", "varchar", length=200, gen=lambda i, t: odd(i) or "温度超上限"),
        col("occurred_at", "timestamp", gen=lambda i, t: rand_ts()),
        # 报警时正在生产的批号 (停机时为空): 与 lims/wms/trace 的 batch_no 同源, 跨源关联用 (指标4)
        col("batch_no", "varchar", length=20, gen=lambda i, t: None if i % 5 == 0 else BATCHES[i % len(BATCHES)][0]),
        col("ack_by", "varchar", length=20, gen=lambda i, t: None if i % 8 == 0 else f"操作{i % 20 + 1:02d}")],
        indexes=[{"columns": ["equip_code", "occurred_at"]}, {"columns": ["batch_no"]}], rows=500),
]

WMS = [  # 仓储物流 → MySQL
    table("warehouse", "仓库主数据", [
        col("warehouse_code", "varchar", length=10, pk=True, gen=lambda i, t: f"WH{i:02d}"),
        col("warehouse_name", "varchar", length=40, gen=lambda i, t: ["原料库", "辅料库", "成品库",
                                                                       "包材库", "不合格品库", "备品备件库"][i % 6]),
        col("temp_zone", "varchar", length=12, gen=lambda i, t: ["常温", "阴凉", "冷藏"][i % 3]),
        col("manager", "varchar", length=20, gen=lambda i, t: f"仓管{i:02d}")], rows=6),
    table("storage_area", "库区", [
        col("area_id", "integer", pk=True, autoincrement=True),
        col("warehouse_code", "varchar", length=10, nullable=False, gen=lambda i, t: f"WH{i % 6 + 1:02d}"),
        col("area_name", "varchar", length=30, gen=lambda i, t: f"{chr(65 + i % 6)}区{i % 10}"),
        col("capacity", "decimal", precision=12, scale=2, gen=lambda i, t: money(R.randint(100, 5000)))], rows=36),
    table("inbound_order", "入库单", [
        col("inbound_no", "varchar", length=24, pk=True, gen=lambda i, t: f"IN{rand_date():%y%m%d}{i:05d}"),
        col("warehouse_code", "varchar", length=10, nullable=False, gen=lambda i, t: f"WH{i % 6 + 1:02d}"),
        col("supplier_code", "varchar", length=10, gen=lambda i, t: SUPPLIERS[i % len(SUPPLIERS)][1]),
        col("inbound_at", "timestamp", gen=lambda i, t: rand_ts()),
        col("status", "varchar", length=12, gen=lambda i, t: ["待验", "合格入库", "拒收"][i % 3]),
        col("note", "varchar", length=200, gen=lambda i, t: odd(i))],
        indexes=[{"columns": ["supplier_code"]}, {"columns": ["inbound_at"]}], rows=400),
    table("inbound_line", "入库单明细", [
        col("line_id", "bigint", pk=True, autoincrement=True),
        col("inbound_no", "varchar", length=24, nullable=False, gen=lambda i, t: f"IN{i % 400 + 1:09d}"),
        col("material_code", "varchar", length=12, nullable=False, gen=lambda i, t: MATERIALS[i % len(MATERIALS)][1]),
        col("material_batch", "varchar", length=20, gen=lambda i, t: f"MB{rand_date():%y%m}{i % 99 + 1:02d}"),
        col("qty", "decimal", precision=14, scale=3, gen=lambda i, t: decimal.Decimal(R.randint(10, 50000)) / 10),
        col("unit", "varchar", length=8, gen=lambda i, t: ["kg", "瓶", "盒", "卷"][i % 4])],
        indexes=[{"columns": ["material_code"]}], rows=1000),
    table("outbound_order", "出库单", [
        col("outbound_no", "varchar", length=24, pk=True, gen=lambda i, t: f"OUT{rand_date():%y%m%d}{i:05d}"),
        col("line_id", "integer", gen=lambda i, t: LINES[i % len(LINES)][0]),
        col("outbound_at", "timestamp", gen=lambda i, t: rand_ts()),
        col("purpose", "varchar", length=40, gen=lambda i, t: ["生产领料", "检验取样", "研发领用", "报废"][i % 4]),
        col("operator", "varchar", length=20, gen=lambda i, t: f"领料人{i % 30 + 1:02d}")], rows=500),
    table("outbound_line", "出库单明细", [
        col("item_id", "bigint", pk=True, autoincrement=True),
        col("outbound_no", "varchar", length=24, nullable=False, gen=lambda i, t: f"OUT{i % 500 + 1:09d}"),
        col("material_code", "varchar", length=12, nullable=False, gen=lambda i, t: MATERIALS[i % len(MATERIALS)][1]),
        col("material_batch", "varchar", length=20, gen=lambda i, t: f"MB{i % 900 + 1:06d}"),
        # 成品出库行走生产批号, 原料出库行只有物料批号 —— 一半记录 batch_no 为空, 同时演示空值与跨源关联
        col("batch_no", "varchar", length=20, gen=lambda i, t: None if i % 2 else BATCHES[i % len(BATCHES)][0]),
        col("qty", "decimal", precision=14, scale=3, gen=lambda i, t: decimal.Decimal(R.randint(1, 20000)) / 10)],
        indexes=[{"columns": ["batch_no"]}], rows=1200),
    table("stock_snapshot", "库存快照", [
        col("snap_id", "bigint", pk=True, autoincrement=True),
        col("snap_date", "date", nullable=False, gen=lambda i, t: rand_date(dt.date(2026, 1, 1), END)),
        col("warehouse_code", "varchar", length=10, nullable=False, gen=lambda i, t: f"WH{i % 6 + 1:02d}"),
        col("material_code", "varchar", length=12, nullable=False, gen=lambda i, t: MATERIALS[i % len(MATERIALS)][1]),
        col("material_batch", "varchar", length=20, nullable=False, gen=lambda i, t: f"MB{i % 900 + 1:06d}"),
        col("qty", "decimal", precision=14, scale=3, gen=lambda i, t: decimal.Decimal(R.randint(0, 80000)) / 10),
        col("locked", "boolean", gen=lambda i, t: i % 17 == 0)],
        indexes=[{"columns": ["snap_date", "material_code"]}], rows=1500),
    table("material_lot", "物料批次档案", [
        col("lot_id", "bigint", pk=True, autoincrement=True),
        col("material_code", "varchar", length=12, nullable=False, gen=lambda i, t: MATERIALS[i % len(MATERIALS)][1]),
        col("supplier_batch", "varchar", length=30, gen=lambda i, t: f"SB{i:06d}"),
        col("produce_date", "date", gen=lambda i, t: rand_date()),
        col("expiry_date", "date", gen=lambda i, t: rand_date(AS_OF, AS_OF + dt.timedelta(days=900))),
        col("coa_no", "varchar", length=30, gen=lambda i, t: None if i % 6 else f"COA{i:05d}")], rows=400),
    table("transport_trip", "运输在途", [
        col("trip_id", "bigint", pk=True, autoincrement=True),
        col("trip_no", "varchar", length=24, unique=True, gen=lambda i, t: f"TR{i:07d}"),
        col("supplier_code", "varchar", length=10, gen=lambda i, t: SUPPLIERS[i % len(SUPPLIERS)][1]),
        col("depart_at", "timestamp", gen=lambda i, t: rand_ts()),
        col("arrive_at", "timestamp", gen=lambda i, t: None if i % 12 == 0 else rand_ts()),
        col("temp_max", "decimal", precision=6, scale=2, gen=lambda i, t: money(R.uniform(2, 30))),
        col("carrier", "varchar", length=60, gen=lambda i, t: odd(i) or "顺捷物流")], rows=300),
    table("count_diff", "盘点差异", [
        col("diff_id", "bigint", pk=True, autoincrement=True),
        col("count_date", "date", gen=lambda i, t: rand_date(dt.date(2026, 1, 1), END)),
        col("warehouse_code", "varchar", length=10, gen=lambda i, t: f"WH{i % 6 + 1:02d}"),
        col("material_code", "varchar", length=12, gen=lambda i, t: MATERIALS[i % len(MATERIALS)][1]),
        col("material_batch", "varchar", length=20, gen=lambda i, t: f"MB{i % 900 + 1:06d}"),
        col("book_qty", "decimal", precision=14, scale=3, gen=lambda i, t: money(R.randint(10, 900))),
        col("actual_qty", "decimal", precision=14, scale=3, gen=lambda i, t: money(R.randint(10, 900))),
        col("reason", "varchar", length=200, gen=lambda i, t: odd(i))], rows=200),
]

LIMS = [  # 检验实验室 → 达梦 DM8
    table("test_item", "检验项目", [
        col("item_code", "varchar", length=12, pk=True, gen=lambda i, t: f"TI{i:03d}"),
        col("item_name", "varchar", length=60, gen=lambda i, t: ["含量测定", "有关物质", "水分", "pH", "可见异物",
                                                                 "不溶性微粒", "溶出度", "微生物限度", "细菌内毒素", "粒度"][i % 10]),
        col("unit", "varchar", length=12, gen=lambda i, t: ["%", "瓶", "cfu/g", "EU/ml", None][i % 5]),
        col("method_ref", "varchar", length=30, gen=lambda i, t: f"ChP四部 {i % 90 + 10}")], rows=24),
    table("test_method", "检验方法版本", [
        col("method_id", "integer", pk=True, autoincrement=True),
        col("item_code", "varchar", length=12, nullable=False, gen=lambda i, t: f"TI{i % 24 + 1:03d}"),
        col("version", "varchar", length=10, gen=lambda i, t: f"V{i % 5 + 1}.0"),
        col("effective_date", "date", gen=lambda i, t: rand_date(dt.date(2023, 1, 1), END)),
        col("approved_by", "varchar", length=20, gen=lambda i, t: f"质量{i % 6 + 1:02d}"),
        col("content", "text", gen=lambda i, t: odd(i))], rows=80),
    table("instrument", "分析仪器", [
        col("instr_code", "varchar", length=16, pk=True, gen=lambda i, t: f"INS{i:03d}"),
        col("instr_name", "varchar", length=60, gen=lambda i, t: ["高效液相色谱仪", "气相色谱仪", "紫外分光光度计",
                                                                  "水分测定仪", "溶出仪", "粒子计数器"][i % 6]),
        col("serial_no", "varchar", length=40, unique=True, gen=lambda i, t: f"SN{i:08d}"),
        col("equip_code", "varchar", length=20, gen=lambda i, t: EQUIPS[i % len(EQUIPS)][1]),
        col("last_calib", "date", gen=lambda i, t: rand_date()),
        col("status", "varchar", length=10, gen=lambda i, t: ["在用", "在用", "停用", "待校准"][i % 4])], rows=40),
    table("sample_receive", "样品接收", [
        col("receive_id", "bigint", pk=True, autoincrement=True),
        col("sample_no", "varchar", length=24, unique=True, gen=lambda i, t: f"SAM{i:07d}"),
        col("batch_no", "varchar", length=20, nullable=False, gen=lambda i, t: BATCHES[i % len(BATCHES)][0]),
        col("product_id", "integer", nullable=False, gen=lambda i, t: BATCHES[i % len(BATCHES)][1]),
        col("received_at", "timestamp", gen=lambda i, t: rand_ts()),
        col("qty", "decimal", precision=10, scale=3, gen=lambda i, t: decimal.Decimal(R.randint(5, 5000)) / 10),
        col("receiver", "varchar", length=20, gen=lambda i, t: f"取样{i % 12 + 1:02d}")],
        indexes=[{"columns": ["batch_no"]}], rows=600),
    table("lab_task", "检验任务", [
        col("task_id", "bigint", pk=True, autoincrement=True),
        col("sample_no", "varchar", length=24, nullable=False, gen=lambda i, t: f"SAM{i % 600 + 1:07d}"),
        col("item_code", "varchar", length=12, nullable=False, gen=lambda i, t: f"TI{i % 24 + 1:03d}"),
        col("assignee", "varchar", length=20, gen=lambda i, t: f"检验员{i % 18 + 1:02d}"),
        col("created_at", "timestamp", gen=lambda i, t: rand_ts()),
        col("due_at", "timestamp", gen=lambda i, t: None if i % 10 else rand_ts()),
        col("state", "varchar", length=10, gen=lambda i, t: ["待检", "在检", "完成", "完成", "复核"][i % 5])],
        indexes=[{"columns": ["item_code", "state"]}], rows=1200),
    table("lab_result", "检验结果", [
        col("result_id", "bigint", pk=True, autoincrement=True),
        col("task_id", "bigint", nullable=False, gen=lambda i, t: i % 1200 + 1),
        col("value_num", "decimal", precision=14, scale=4, gen=lambda i, t: None if i % 23 else decimal.Decimal(R.randint(800000, 1200000)) / 10000),
        col("value_text", "varchar", length=60, gen=lambda i, t: odd(i)),
        col("spec_low", "decimal", precision=14, scale=4, gen=lambda i, t: decimal.Decimal("95.0000")),
        col("spec_high", "decimal", precision=14, scale=4, gen=lambda i, t: decimal.Decimal("105.0000")),
        col("is_pass", "smallint", gen=lambda i, t: [1, 1, 1, 1, 0][i % 5]),
        col("tested_at", "timestamp", gen=lambda i, t: rand_ts())], rows=1200),
    table("reagent_lot", "试剂批号", [
        col("reagent_id", "integer", pk=True, autoincrement=True),
        col("reagent_name", "varchar", length=60, gen=lambda i, t: ["乙腈(色谱级)", "磷酸", "氢氧化钠",
                                                                    "氯化钠对照品", "标准菌株"][i % 5]),
        col("lot_no", "varchar", length=30, unique=True, gen=lambda i, t: f"RG{i:06d}"),
        col("supplier_code", "varchar", length=10, gen=lambda i, t: SUPPLIERS[i % len(SUPPLIERS)][1]),
        col("expiry_date", "date", gen=lambda i, t: rand_date(AS_OF, AS_OF + dt.timedelta(days=700))),
        col("opened", "boolean", gen=lambda i, t: i % 2 == 0)], rows=60),
    table("oos_record", "检验偏差 OOS", [
        col("oos_no", "varchar", length=24, pk=True, gen=lambda i, t: f"OOS{2026}{i:05d}"),
        col("batch_no", "varchar", length=20, nullable=False, gen=lambda i, t: BATCHES[i % len(BATCHES)][0]),
        col("item_code", "varchar", length=12, nullable=False, gen=lambda i, t: f"TI{i % 24 + 1:03d}"),
        col("found_at", "timestamp", gen=lambda i, t: rand_ts()),
        col("level", "varchar", length=10, gen=lambda i, t: ["轻微", "主要", "严重"][i % 3]),
        col("investigation", "text", gen=lambda i, t: odd(i)),
        col("closed_at", "timestamp", gen=lambda i, t: None if i % 7 == 0 else rand_ts())],
        indexes=[{"columns": ["batch_no"]}], rows=150),
    table("coc_release", "批次放行单", [
        col("release_id", "bigint", pk=True, autoincrement=True),
        col("batch_no", "varchar", length=20, nullable=False, gen=lambda i, t: BATCHES[i % len(BATCHES)][0]),
        col("coc_no", "varchar", length=30, unique=True, gen=lambda i, t: f"COC{i:06d}"),
        col("released", "smallint", gen=lambda i, t: [1, 1, 0][i % 3]),
        col("release_by", "varchar", length=20, gen=lambda i, t: f"QA{i % 8 + 1:02d}"),
        col("release_at", "timestamp", gen=lambda i, t: rand_ts())],
        indexes=[{"columns": ["batch_no"]}], rows=600),
    table("tester_cert", "检验人员资质", [
        col("cert_id", "integer", pk=True, autoincrement=True),
        col("tester", "varchar", length=20, nullable=False, gen=lambda i, t: f"检验员{i % 18 + 1:02d}"),
        col("item_code", "varchar", length=12, nullable=False, gen=lambda i, t: f"TI{i % 24 + 1:03d}"),
        col("certified_at", "date", gen=lambda i, t: rand_date(dt.date(2022, 1, 1), END)),
        col("valid_until", "date", gen=lambda i, t: rand_date(AS_OF, AS_OF + dt.timedelta(days=800))),
        col("remark", "varchar", length=200, gen=lambda i, t: odd(i))], rows=180),
]

SRM = [  # 供应商与采购 → 金仓 KingbaseES
    table("supplier", "供应商主数据", [
        col("supplier_code", "varchar", length=10, pk=True, gen=lambda i, t: SUPPLIERS[i % len(SUPPLIERS)][1]),
        col("supplier_name", "varchar", length=80, nullable=False, gen=lambda i, t: SUPPLIERS[i % len(SUPPLIERS)][2]),
        col("supplier_type", "varchar", length=16, gen=lambda i, t: ["原料药", "辅料", "包材", "设备", "服务"][i % 5]),
        col("country", "varchar", length=20, gen=lambda i, t: "中国"),
        col("audit_grade", "varchar", length=8, gen=lambda i, t: ["A", "A", "B", "C"][i % 4]),
        col("contact_note", "varchar", length=200, gen=lambda i, t: odd(i))], rows=16),
    table("supplier_qualify", "供应商资质证照", [
        col("qualify_id", "integer", pk=True, autoincrement=True),
        col("supplier_code", "varchar", length=10, nullable=False, gen=lambda i, t: SUPPLIERS[i % len(SUPPLIERS)][1]),
        col("license_type", "varchar", length=20, gen=lambda i, t: ["药品生产许可证", "GMP 符合性", "营业执照",
                                                                     "危化品经营许可"][i % 4]),
        col("license_no", "varchar", length=40, gen=lambda i, t: f"XK{i:010d}"),
        col("issue_date", "date", gen=lambda i, t: rand_date(dt.date(2020, 1, 1), END)),
        col("valid_until", "date", gen=lambda i, t: rand_date(AS_OF, AS_OF + dt.timedelta(days=1500)))], rows=64),
    table("material_supplier", "物料供应商关系", [
        col("rel_id", "integer", pk=True, autoincrement=True),
        col("material_code", "varchar", length=12, nullable=False, gen=lambda i, t: MATERIALS[i % len(MATERIALS)][1]),
        col("supplier_code", "varchar", length=10, nullable=False, gen=lambda i, t: SUPPLIERS[i % len(SUPPLIERS)][1]),
        col("primary_flag", "boolean", gen=lambda i, t: i % 3 == 0),
        col("lead_days", "smallint", gen=lambda i, t: 3 + i % 57)],
        indexes=[{"columns": ["material_code", "supplier_code"], "unique": True}], rows=80),
    table("purchase_order", "采购订单", [
        col("po_no", "varchar", length=20, pk=True, gen=lambda i, t: f"PO{i:09d}"),
        col("supplier_code", "varchar", length=10, nullable=False, gen=lambda i, t: SUPPLIERS[i % len(SUPPLIERS)][1]),
        col("order_date", "date", gen=lambda i, t: rand_date()),
        col("expect_date", "date", gen=lambda i, t: None if i % 14 else rand_date()),
        col("currency", "varchar", length=6, gen=lambda i, t: "CNY"),
        col("amount", "decimal", precision=16, scale=2, gen=lambda i, t: money(R.randint(5000, 3000000))),
        col("status", "varchar", length=12, gen=lambda i, t: ["待确认", "已确认", "部分到货", "完成", "取消"][i % 5])],
        indexes=[{"columns": ["supplier_code"]}, {"columns": ["order_date"]}], rows=500),
    table("purchase_order_line", "采购订单明细", [
        col("po_line_id", "bigint", pk=True, autoincrement=True),
        col("po_no", "varchar", length=20, nullable=False, gen=lambda i, t: f"PO{i % 500 + 1:09d}"),
        col("material_code", "varchar", length=12, nullable=False, gen=lambda i, t: MATERIALS[i % len(MATERIALS)][1]),
        col("qty", "decimal", precision=14, scale=3, gen=lambda i, t: decimal.Decimal(R.randint(10, 90000)) / 10),
        col("price", "decimal", precision=12, scale=4, gen=lambda i, t: decimal.Decimal(R.randint(100, 99999)) / 100),
        col("delivered_qty", "decimal", precision=14, scale=3, gen=lambda i, t: None if i % 19 else decimal.Decimal(R.randint(1, 50000)) / 10)],
        indexes=[{"columns": ["po_no"]}], rows=1200),
    table("price_agreement", "价格协议", [
        col("agree_id", "integer", pk=True, autoincrement=True),
        col("supplier_code", "varchar", length=10, nullable=False, gen=lambda i, t: SUPPLIERS[i % len(SUPPLIERS)][1]),
        col("material_code", "varchar", length=12, nullable=False, gen=lambda i, t: MATERIALS[i % len(MATERIALS)][1]),
        col("unit_price", "decimal", precision=12, scale=4, gen=lambda i, t: decimal.Decimal(R.randint(100, 88888)) / 100),
        col("valid_from", "date", gen=lambda i, t: rand_date(dt.date(2025, 1, 1), END)),
        col("valid_to", "date", gen=lambda i, t: rand_date(AS_OF, AS_OF + dt.timedelta(days=400)))], rows=200),
    table("audit_record", "现场审计", [
        col("audit_id", "integer", pk=True, autoincrement=True),
        col("supplier_code", "varchar", length=10, nullable=False, gen=lambda i, t: SUPPLIERS[i % len(SUPPLIERS)][1]),
        col("audit_date", "date", gen=lambda i, t: rand_date()),
        col("auditor", "varchar", length=20, gen=lambda i, t: f"审计员{i % 9 + 1:02d}"),
        col("score", "decimal", precision=6, scale=2, gen=lambda i, t: None if i % 13 else money(R.uniform(60, 99))),
        col("conclusion", "varchar", length=20, gen=lambda i, t: ["通过", "限期整改", "不通过"][i % 3]),
        col("finding", "text", gen=lambda i, t: odd(i))], rows=90),
    table("delivery_eval", "交付表现", [
        col("eval_id", "bigint", pk=True, autoincrement=True),
        col("supplier_code", "varchar", length=10, nullable=False, gen=lambda i, t: SUPPLIERS[i % len(SUPPLIERS)][1]),
        col("eval_month", "varchar", length=8, gen=lambda i, t: f"{rand_date():%Y-%m}"),
        col("on_time_rate", "decimal", precision=5, scale=2, gen=lambda i, t: money(R.uniform(70, 100))),
        col("reject_batches", "integer", gen=lambda i, t: R.randint(0, 5)),
        col("note", "varchar", length=200, gen=lambda i, t: odd(i))],
        indexes=[{"columns": ["supplier_code", "eval_month"]}], rows=400),
    table("supplier_contact", "联系人", [
        col("contact_id", "integer", pk=True, autoincrement=True),
        col("supplier_code", "varchar", length=10, nullable=False, gen=lambda i, t: SUPPLIERS[i % len(SUPPLIERS)][1]),
        col("person_name", "varchar", length=30, gen=lambda i, t: f"联系人{i % 40 + 1:02d}"),
        col("role", "varchar", length=20, gen=lambda i, t: ["质量负责人", "销售", "物流"][i % 3]),
        col("phone", "varchar", length=24, gen=lambda i, t: None if i % 5 == 0 else f"138{i:08d}")], rows=60),
    table("supplier_bank", "结算账户", [
        col("bank_id", "integer", pk=True, autoincrement=True),
        col("supplier_code", "varchar", length=10, nullable=False, gen=lambda i, t: SUPPLIERS[i % len(SUPPLIERS)][1]),
        col("bank_name", "varchar", length=60, gen=lambda i, t: ["工商银行", "建设银行", "招商银行", "中国银行"][i % 4]),
        col("account_no", "varchar", length=40, gen=lambda i, t: f"62{i:016d}"),
        col("default_flag", "boolean", gen=lambda i, t: i % 3 == 0)], rows=40),
]

HR = [  # 车间人员与培训 → SQLite (1-D2 的第 6 种数据源)
    table("staff", "车间人员", [
        col("staff_no", "varchar", length=12, pk=True, gen=lambda i, t: f"EMP{i:04d}"),
        col("staff_name", "varchar", length=30, gen=lambda i, t: f"员工{i:02d}"),
        col("line_id", "integer", gen=lambda i, t: LINES[i % len(LINES)][0]),
        col("post", "varchar", length=20, gen=lambda i, t: ["操作工", "班长", "工艺员", "维修工"][i % 4]),
        col("hired_at", "date", gen=lambda i, t: rand_date(dt.date(2016, 1, 1), END))], rows=60),
    table("shift_schedule", "排班", [
        col("schedule_id", "integer", pk=True, autoincrement=True),
        col("staff_no", "varchar", length=12, nullable=False, gen=lambda i, t: f"EMP{i % 60 + 1:04d}"),
        col("work_date", "date", nullable=False, gen=lambda i, t: rand_date(dt.date(2026, 6, 1), END)),
        col("shift", "varchar", length=8, gen=lambda i, t: ["早班", "中班", "夜班"][i % 3]),
        col("line_id", "integer", gen=lambda i, t: LINES[i % len(LINES)][0])],
        indexes=[{"columns": ["work_date", "line_id"]}], rows=800),
    table("training_course", "培训课程", [
        col("course_code", "varchar", length=12, pk=True, gen=lambda i, t: f"TC{i:03d}"),
        col("course_name", "varchar", length=60, gen=lambda i, t: ["GMP 基础", "数据完整性", "设备操作",
                                                                   "安全生产", "清洁验证"][i % 5]),
        col("hours", "decimal", precision=5, scale=1, gen=lambda i, t: decimal.Decimal(R.choice([2, 4, 8, 16])))], rows=20),
    table("training_record", "培训记录", [
        col("record_id", "integer", pk=True, autoincrement=True),
        col("staff_no", "varchar", length=12, nullable=False, gen=lambda i, t: f"EMP{i % 60 + 1:04d}"),
        col("course_code", "varchar", length=12, nullable=False, gen=lambda i, t: f"TC{i % 20 + 1:03d}"),
        col("done_at", "date", gen=lambda i, t: rand_date()),
        col("score", "decimal", precision=5, scale=1, gen=lambda i, t: None if i % 11 else decimal.Decimal(R.randint(60, 100))),
        col("valid_until", "date", gen=lambda i, t: None if i % 9 else rand_date(AS_OF, AS_OF + dt.timedelta(days=700)))],
        rows=600),
]

SCHEMA_BY_SOURCE = {"eam": EAM, "wms": WMS, "lims": LIMS, "srm": SRM, "hr": HR}


# ---------------------------------------------------------------- 达梦写入 (无 Python 驱动, 走容器内 disql)
# disql 的客户端按"双字节汉字"切词: UTF-8 里 3 字节汉字的末字节会和后面的字节配成一对, 遇到紧跟引号时
# 就把闭引号吃掉 -> -2007/-2048 语法错误 (是否踩中取决于上下文字节, 中文数据不可能全是偶数字节)。
# 送 GBK 字节则一切正常, 且落库的是正确的 UTF-8 (RAWTOHEX 与 '溶出度'.encode('utf-8') 逐字节相同),
# 回显/报错文本同样按 GBK 编解码。
def dm_script(sql: str) -> str:
    try:
        payload = sql.encode("gbk")
    except UnicodeEncodeError as e:
        raise RuntimeError(f"语句含 GBK 码表外的字符, disql 无法送进达梦: {e}") from None
    r = subprocess.run(
        ["docker", "exec", "-i", "zz-dm-test", "bash", "-lc",
         "export LD_LIBRARY_PATH=/home/dmdba/dmdbms/bin:$LD_LIBRARY_PATH;"
         f" exec /home/dmdba/dmdbms/bin/disql -S SYSDBA/{PW}@127.0.0.1:5236"],
        input=payload, capture_output=True)
    out = (r.stdout + r.stderr).decode("gbk", "replace")
    # disql 的错误一律是 `[-NNNN]:...` 这一行 (语法错误/唯一约束/对象不存在都是这个格式), 成功则是
    # "executed successfully" / "affect rows N"; 另外 disql 默认非自动提交, 批尾不带 COMMIT 会被回滚。
    if r.returncode != 0 or re.search(r"\[-\d+\]", out) or "错误" in out:
        raise RuntimeError("达梦执行失败:\n" + out[-3000:])
    return out


def dm_existing_tables(names: list[str]) -> set[str]:
    """查已存在的表名。结果行带 LINEID 前缀, 所以给每行加一个 HAS_ 标记再按第二个字段取。"""
    inlist = ", ".join(f"'{n}'" for n in names)
    out = dm_script("SELECT 'HAS_' || TABLE_NAME FROM ALL_TABLES"
                    f" WHERE OWNER = 'SYSDBA' AND TABLE_NAME IN ({inlist});")
    found = set()
    for ln in out.splitlines():
        parts = ln.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].startswith("HAS_"):
            found.add(parts[1][4:].lower())
    return found


def ensure_dameng_ro():
    """建达梦只读账号并对 SYSDBA 下所有表授权 (幂等)。

    达梦没有 CREATE USER IF NOT EXISTS, 所以先查 DBA_USERS 再决定是否建号;
    重复 GRANT 是空操作, 因此每次灌数后都重跑一遍, 新表也能拿到授权。
    """
    out = dm_script("SELECT 'U_' || USERNAME FROM DBA_USERS WHERE USERNAME = 'ASKDATA_RO';")
    user_exists = any(p == "U_ASKDATA_RO" for ln in out.splitlines() for p in ln.split())
    out = dm_script("SELECT 'T_' || TABLE_NAME FROM ALL_TABLES WHERE OWNER = 'SYSDBA';")
    tables = sorted({p[2:] for ln in out.splitlines() for p in ln.split() if p.startswith("T_")})
    stmts = []
    if not user_exists:
        stmts += ['CREATE USER "askdata_ro" IDENTIFIED BY "askdata_ro";',
                  'GRANT "PUBLIC" TO "askdata_ro";']
    stmts += [f'GRANT SELECT ON "SYSDBA"."{t}" TO "askdata_ro";' for t in tables]
    if stmts:
        dm_script("\n".join(stmts + ["COMMIT;"]))
    print(f"  lims  达梦只读账号 askdata_ro {'已存在' if user_exists else '已创建'}, 授权 {len(tables)} 张表")


def dm_literal(v):
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float, decimal.Decimal)):
        return str(v)
    if isinstance(v, dt.datetime):
        return "'" + v.strftime("%Y-%m-%d %H:%M:%S") + "'"
    if isinstance(v, dt.date):
        return "'" + v.strftime("%Y-%m-%d") + "'"
    return "'" + str(v).replace("'", "''") + "'"


def seed_dameng(tables, force):
    existing = dm_existing_tables([t["table"] for t in tables])
    made = rows_done = 0
    for t in tables:
        spec = ir_of(t)
        qname = dd.quote(t["table"], "dameng")
        if t["table"] in existing:
            if not force:
                continue                              # 库里已有这张表, 不重复灌 (达梦没有 CREATE TABLE IF NOT EXISTS)
            stmts = [f"DROP TABLE {qname};"]          # 也没有 DROP TABLE IF EXISTS, 所以先查存在再删
        else:
            stmts = []
        stmts += [s + ";" for s in ddl_apply.plan(spec, "dameng")["statements"]]
        cols, rows = build_rows(t)
        collist = ", ".join(dd.quote(c, "dameng") for c in cols)
        ident = any(c.autoincrement for c in spec.columns)
        if ident:
            # 达梦的 IDENTITY(1,1) 列默认拒绝显式赋值, 不开 IDENTITY_INSERT 就写不进指定主键,
            # 五库同一批数据的 id 就对不上, 跨源关联 (指标4) 会断。
            stmts.append(f"SET IDENTITY_INSERT {qname} ON;")
        for r in rows:
            stmts.append(f"INSERT INTO {qname} ({collist}) VALUES ({', '.join(dm_literal(v) for v in r)});")
        if ident:
            stmts.append(f"SET IDENTITY_INSERT {qname} OFF;")
        stmts.append("COMMIT;")                       # disql 默认不自动提交, 漏掉这行整表数据会被回滚
        out = dm_script("\n".join(stmts))             # 一表一趟: 最大一表 600 行, stdin 装得下, 也不用担心分批切断
        rows_done += sum(int(n) for n in re.findall(r"affect rows (\d+)", out))
        made += 1
    # force 时已存在的表是删了重建的, 都算在 made 里; 否则跳过的那些算 existed
    return made, rows_done, 0 if force else len(existing)


# ---------------------------------------------------------------- 通用 SQL 写入
class Writer:
    """psycopg2 / pymysql / sqlite3 三种客户端的统一薄壳 (达梦与 Neo4j 各有专门路径)。"""

    def __init__(self, cfg):
        self.cfg = cfg
        self.target = cfg["type"]
        self.ph = "?" if self.target == "sqlite" else "%s"
        if self.target == "sqlite":
            os.makedirs(os.path.dirname(cfg["database"]), exist_ok=True)
            self.conn = sqlite3.connect(cfg["database"])
        else:
            from askdata import connectors
            self.conn = connectors.get(self.target).opener(cfg, 30000, writable=True)

    @contextlib.contextmanager
    def _cur(self):
        cur = self.conn.cursor()          # sqlite3 的 Cursor 没有 __exit__, 统一自己负责关闭
        try:
            yield cur
        finally:
            cur.close()

    def execute(self, sql, params=None):
        with self._cur() as cur:
            cur.execute(sql, params or ())
        self.conn.commit()

    def insert_many(self, table_name, columns, rows):
        if not rows:
            return 0
        cols = ", ".join(dd.quote(c, self.target) for c in columns)
        sql = f"INSERT INTO {dd.quote(table_name, self.target)} ({cols}) VALUES ({', '.join([self.ph] * len(columns))})"
        data = [tuple(self.bind(v) for v in r) for r in rows]
        with self._cur() as cur:
            cur.executemany(sql, data)
            n = cur.rowcount
        self.conn.commit()
        return n

    def bind(self, v):
        if self.target != "sqlite":
            return v
        if isinstance(v, bool):
            return int(v)
        if isinstance(v, (dt.datetime, dt.date)):
            return v.isoformat()
        if isinstance(v, decimal.Decimal):
            return str(v)
        return v

    def table_exists(self, table_name):
        with self._cur() as cur:
            if self.target == "sqlite":
                cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND lower(name)=lower(?)", (table_name,))
            elif self.target == "mysql":
                cur.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema=%s AND LOWER(table_name)=LOWER(%s)",
                            (self.cfg["database"], table_name))
            else:
                cur.execute("SELECT count(*) FROM information_schema.tables WHERE LOWER(table_name)=LOWER(%s)", (table_name,))
            return bool(cur.fetchone()[0])

    def count_tables(self):
        with self._cur() as cur:
            if self.target == "sqlite":
                cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
            elif self.target == "mysql":
                cur.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema=%s", (self.cfg["database"],))
            elif self.target == "kingbase":
                # 金仓把用户表放在大写 PUBLIC 模式, 且镜像自带 5 张 pathman_* 扩展表, 都不算业务表
                cur.execute("SELECT count(*) FROM information_schema.tables WHERE UPPER(table_schema) = 'PUBLIC'"
                            " AND table_name NOT LIKE 'pathman%'")
            else:
                cur.execute("SELECT count(*) FROM information_schema.tables WHERE LOWER(table_schema) NOT IN"
                            " ('information_schema','pg_catalog','sys_catalog','public_backup')")
            return int(cur.fetchone()[0])

    def close(self):
        self.conn.close()


def sqlite_ddl(spec):
    """SQLite 不在五库方言编译器目标内, 单独给一份最小 DDL (1-D2 用它验证"新增一种数据源不改核心代码")。"""
    ty = {"integer": "INTEGER", "bigint": "INTEGER", "smallint": "INTEGER", "decimal": "NUMERIC",
          "varchar": "TEXT", "text": "TEXT", "boolean": "INTEGER", "date": "TEXT", "timestamp": "TEXT",
          "json": "TEXT", "blob": "BLOB", "uuid": "TEXT"}
    lines = []
    for c in spec.columns:
        frag = f'"{c.name}" {ty[c.type]}'
        if c.pk:
            frag += " PRIMARY KEY"
        elif not c.nullable:
            frag += " NOT NULL"
        if c.unique and not c.pk:
            frag += " UNIQUE"
        lines.append(frag)
    stmts = [f'CREATE TABLE "{spec.table}" (' + ", ".join(lines) + ")"]
    for idx in spec.indexes:
        name = idx.name or f"idx_{spec.table}_{'_'.join(idx.columns)}"
        uniq = "UNIQUE " if idx.unique else ""
        stmts.append(f'CREATE {uniq}INDEX "{name}" ON "{spec.table}" (' + ", ".join(f'"{c}"' for c in idx.columns) + ")")
    return stmts


def build_rows(t):
    cols = [c["name"] for c in t["cols"]]
    rows = []
    for i in range(1, t["rows"] + 1):
        row = []
        for c in t["cols"]:
            if c["gen"]:
                v = c["gen"](i, t)
            elif c["opts"].get("autoincrement"):
                v = i
            else:
                v = fallback_value(c, i)
            row.append(v)
        rows.append(row)
    return cols, rows


def fallback_value(c, i):
    ty = c["type"]
    if ty in ("integer", "bigint", "smallint"):
        return R.randint(1, 500)
    if ty == "decimal":
        return money(R.uniform(1, 9999))
    if ty == "boolean":
        return R.random() > 0.5
    if ty == "date":
        return rand_date()
    if ty == "timestamp":
        return rand_ts()
    return odd(i)


def ensure_kingbase_db(cfg):
    """金仓实例初始化时不会建 zz 库, 首次灌数前补上 (连接自带的 SECURITY 库来建库)。"""
    import psycopg2
    admin = dict(cfg, dbname="SECURITY")
    conn = psycopg2.connect(host=admin["host"], port=admin["port"], dbname=admin["dbname"],
                            user=admin["user"], password=admin["password"], connect_timeout=10)
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM sys_database WHERE datname = %s", (cfg["database"],))
            if not cur.fetchall():
                cur.execute(f'CREATE DATABASE "{cfg["database"]}" WITH ENCODING = \'UTF8\'')
    finally:
        conn.close()


def seed_sql_source(code, cfg, tables, force):
    if cfg["type"] == "kingbase":
        ensure_kingbase_db(cfg)
    w = Writer(cfg)
    made = rows_done = existed = 0
    try:
        for t in tables:
            spec = ir_of(t)
            if not force and w.table_exists(t["table"]):
                existed += 1
                continue
            if force and w.table_exists(t["table"]):
                w.execute(f"DROP TABLE IF EXISTS {dd.quote(t['table'], w.target)}")
            stmts = sqlite_ddl(spec) if w.target == "sqlite" else ddl_apply.plan(spec, w.target)["statements"]
            for s in stmts:
                w.execute(s)
            cols, rows = build_rows(t)
            rows_done += w.insert_many(t["table"], cols, rows)
            made += 1
        total = w.count_tables()
    finally:
        w.close()
    return made, rows_done, total, existed


# ---------------------------------------------------------------- 图谱 (Neo4j)
def seed_graph(force):
    from askdata import connectors
    conn = connectors.get("neo4j").opener(SOURCES["trace"], 30000, writable=True)
    with conn.cursor() as cur:
        def q(cypher, rows):
            cur.execute(cypher, {"rows": rows})      # 连接器的薄壳只认位置参数 params, $rows 是 Cypher 里的参数名
        if force:
            cur.execute("MATCH (n) DETACH DELETE n")
        cur.execute("CREATE CONSTRAINT batch_no IF NOT EXISTS FOR (b:Batch) REQUIRE b.batch_no IS UNIQUE")
        cur.execute("CREATE CONSTRAINT equip_code IF NOT EXISTS FOR (e:Equipment) REQUIRE e.equip_code IS UNIQUE")
        cur.execute("CREATE CONSTRAINT material_code IF NOT EXISTS FOR (m:Material) REQUIRE m.material_code IS UNIQUE")
        cur.execute("CREATE INDEX dev_state IF NOT EXISTS FOR (d:Deviation) ON (d.state)")
        q("UNWIND $rows AS r MERGE (l:ProductionLine {line_id: r.line_id}) SET l.line_name = r.line_name",
                    rows=[{"line_id": l[0], "line_name": l[1]} for l in LINES])
        q("UNWIND $rows AS r MERGE (p:Product {product_id: r.product_id})"
                    " SET p.product_name = r.product_name, p.dosage_form = r.dosage_form",
                    rows=[{"product_id": p[0], "product_name": p[1], "dosage_form": p[2]} for p in PRODUCTS])
        q("UNWIND $rows AS r MERGE (e:Equipment {equip_code: r.equip_code})"
                    " SET e.equip_name = r.equip_name, e.line_id = r.line_id",
                    rows=[{"equip_code": e[1], "equip_name": e[2], "line_id": e[3]} for e in EQUIPS])
        q("UNWIND $rows AS r MERGE (m:Material {material_code: r.material_code}) SET m.material_name = r.material_name",
                    rows=[{"material_code": m[1], "material_name": m[2]} for m in MATERIALS])
        q("UNWIND $rows AS r MERGE (s:Supplier {supplier_code: r.supplier_code}) SET s.supplier_name = r.supplier_name",
                    rows=[{"supplier_code": s[1], "supplier_name": s[2]} for s in SUPPLIERS])
        q("UNWIND $rows AS r MERGE (b:Batch {batch_no: r.batch_no})"
                    " SET b.product_id = r.product_id, b.line_id = r.line_id, b.plan_date = r.plan_date"
                    " WITH b, r MATCH (p:Product {product_id: r.product_id}), (l:ProductionLine {line_id: r.line_id})"
                    " MERGE (b)-[:PRODUCED_OF]->(p) MERGE (b)-[:ON_LINE]->(l)",
                    rows=[{"batch_no": b[0], "product_id": b[1], "line_id": b[2], "plan_date": b[3].isoformat()}
                          for b in BATCHES])
        q("UNWIND $rows AS r MATCH (b:Batch {batch_no: r.batch_no}), (e:Equipment {equip_code: r.equip_code})"
                    " MERGE (b)-[:RUN_ON]->(e)",
                    rows=[{"batch_no": b[0], "equip_code": EQUIPS[(b[2] * 3 + i) % len(EQUIPS)][1]}
                          for i, b in enumerate(BATCHES)])
        q("UNWIND $rows AS r MATCH (b:Batch {batch_no: r.batch_no}), (m:Material {material_code: r.material_code}),"
                    " (s:Supplier {supplier_code: r.supplier_code})"
                    " MERGE (b)-[:USED_MATERIAL]->(m) MERGE (s)-[:SUPPLIES]->(m)",
                    rows=[{"batch_no": b[0], "material_code": MATERIALS[(b[1] + i) % len(MATERIALS)][1],
                           "supplier_code": SUPPLIERS[(b[1] * 2 + i) % len(SUPPLIERS)][1]}
                          for i, b in enumerate(BATCHES)])
        devs = [{"deviation_id": f"DEV{b[3]:%y%m}{i % 9999:04d}", "batch_no": b[0],
                 "level": ["轻微", "主要", "严重"][i % 3], "state": ["关闭", "调查中", "关闭"][i % 3],
                 "cause": ["设备密封老化", "物料粒度偏粗", "温湿度失控", "人为操作偏差"][i % 4]}
                for i, b in enumerate(BATCHES) if not i % 23]
        q("UNWIND $rows AS r MATCH (b:Batch {batch_no: r.batch_no})"
                    " MERGE (d:Deviation {deviation_id: r.deviation_id})"
                    " SET d.level = r.level, d.state = r.state, d.cause = r.cause"
                    " MERGE (d)-[:OCCURRED_ON]->(b)"
                    " MERGE (c:RootCause {cause: r.cause}) MERGE (d)-[:ROOT_CAUSE]->(c)", rows=devs)
        cur.execute("MATCH (n) RETURN count(n)")
        nodes = (cur.fetchone() or [0])[0]
        cur.execute("MATCH ()-[r]->() RETURN count(r)")
        rels = (cur.fetchone() or [0])[0]
    conn.close()
    return f"{nodes} 节点 / {rels} 关系"


# ---------------------------------------------------------------- 入口
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="逗号分隔: eam,wms,lims,srm,hr,trace")
    ap.add_argument("--force", action="store_true", help="先删表再建")
    args = ap.parse_args()
    only = set(args.only.split(",")) if args.only else None

    print(f"数据区间 {START} ~ {END} · 基准日 {AS_OF} · 批号 {len(BATCHES)} 个")
    for code, tables in SCHEMA_BY_SOURCE.items():
        if only and code not in only:
            continue
        expect = sum(t["rows"] for t in tables)
        if code == "lims":
            made, rows_done, existed = seed_dameng(tables, args.force)
            total = existed + made
            db = "达梦"
        else:
            cfg = dict(SOURCES[code]) if code in SOURCES else {"type": "sqlite", "database": SQLITE_FILE,
                                                               "label": "人员培训"}
            made, rows_done, total, existed = seed_sql_source(code, cfg, tables, args.force)
            db = cfg["type"]
        flag = ""
        if made + existed != len(tables):
            flag = f"  ! 库里只有 {made + existed}/{len(tables)} 张表 (--force 重建)"
        elif made and rows_done != expect:
            flag = f"  ! 本次写入 {rows_done} 行, 预期 {expect} 行"
        elif made == 0:
            flag = "  (已灌过, 跳过)"
        print(f"  {code:<5} {SOURCES.get(code, {'label': '人员培训'})['label']:<8} {db:<11} "
              f"建表 {made} 张 / 写入 {rows_done} 行 / 库内 {total} 张表{flag}")
    if not only or "lims" in only:
        ensure_dameng_ro()
    if not only or "trace" in only:
        print(f"  trace 质量追溯图谱   neo4j        {seed_graph(args.force)}")


if __name__ == "__main__":
    main()
