#!/usr/bin/env python3
"""中机实验演示数据生成与快速装载（达梦 ZHONGJI 36 表 + PG zhongji 12 表）。

    services/ai/.venv/bin/python demo/zhongji/generate.py                 # 已存在的表跳过（幂等）
    services/ai/.venv/bin/python demo/zhongji/generate.py --only lims     # 只灌达梦
    services/ai/.venv/bin/python demo/zhongji/generate.py --force         # 删表重建并重灌

性能路径：达梦在容器内用 dmfldr 直装 UTF-8 管道分隔文件（先导数据后建二级索引）；
PG 用 psycopg2 COPY。每张表独立随机种子，任意子集重跑结果一致。
"""
from __future__ import annotations

import argparse
import datetime as dt
import decimal
import io
import os
import random
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import schema as zj  # noqa: E402

from askdata.ddl import apply as ddl_apply  # noqa: E402
from askdata.ddl import compile as dd  # noqa: E402

ROOT = zj.ROOT
DM_CONTAINER = os.environ.get("ZZ_DM_CONTAINER", "zz-dm-test")
DM_PW = os.environ.get("ZZ_PASSWORD", "zztest1234")
PG_CFG = {
    "host": os.environ.get("ZZ_HOST", "127.0.0.1"),
    "port": int(os.environ.get("ZZ_PG_PORT", 15432)),
    "dbname": os.environ.get("ZZ_DB", "zz"),
    "user": os.environ.get("ZZ_DB", "zz"),
    "password": DM_PW,
}

START = dt.date(2023, 1, 1)
END = dt.date(2026, 11, 30)
DAYS = (END - START).days + 1                     # 1095 天
SCHED_DAYS = 1000                                 # 设备排程/机时日数（取最近 1000 天）
SCHED_START = END - dt.timedelta(days=SCHED_DAYS - 1)

SURNAMES = list("林苏陈赵周吴郑王冯褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜")
GIVEN = ["远航", "晓岚", "立群", "文博", "雅琴", "子墨", "思远", "嘉怡", "俊杰", "海燕",
         "国强", "雪梅", "志强", "丽华", "建平", "春燕", "德华", "秀珍", "明辉", "静怡"]
INDUSTRIES = ["新能源汽车", "航空航天", "轨道交通", "风电装备", "工程机械", "电子电器", "医疗器械", "科研院所"]
REGIONS = ["华东", "华北", "华南", "华中", "西南", "西北", "东北"]
COMPANY_A = ["华驰", "天翼", "中恒", "远东风电", "巨石", "星辰", "蓝海", "精诚", "北方重工", "光谷", "长虹", "泰科"]
COMPANY_B = ["汽车部件", "航空科技", "轨道装备", "新能源", "精密机械", "电子科技", "医疗器械", "材料研究院"]

CATALOG_NAMES = [
    # 00-07 力学性能
    "金属拉伸试验", "金属弯曲试验", "夏比冲击试验", "新能源电池包振动可靠性试验", "洛氏硬度试验",
    "布氏硬度试验", "紧固件扭矩试验", "风电齿轮箱疲劳寿命测试",
    # 08-15 可靠性
    "汽车底盘道路模拟试验", "高低温循环试验", "温度冲击试验", "汽车底盘零部件疲劳试验",
    "恒定湿热试验", "交变湿热试验", "防尘防水等级试验", "盐雾腐蚀试验",
    # 16-23 理化
    "金属化学成分光谱分析", "金相组织检验", "非金属夹杂物评级", "晶粒度测定",
    "镀层厚度测量", "表面粗糙度检测", "塑料熔融指数测定", "橡胶硬度测定",
    # 24-31 无损
    "超声探伤检测", "磁粉探伤检测", "渗透探伤检测", "射线探伤检测",
    "工业CT扫描检测", "焊缝质量检测", "铸件内部缺陷检测", "复合材料分层检测",
    # 32-39 环境与 EMC
    "振动冲击试验", "机械冲击试验", "跌落试验", "碰撞试验",
    "传导发射测试", "辐射发射测试", "静电放电抗扰度测试", "电快速瞬变脉冲群测试",
]
EXTRA_CATALOG = [
    "三点弯曲疲劳试验", "轴向疲劳试验", "扭转疲劳试验", "蠕变持久试验", "应力松弛试验",
    "断裂韧性试验", "残余应力测定", "涂层附着力试验", "氙灯老化试验", "紫外老化试验",
    "臭氧老化试验", "霉菌试验", "低气压试验", "砂尘试验", "淋雨试验",
    "正弦振动试验", "随机振动试验", "包装运输试验", "堆码抗压试验", "跌落碰撞试验",
    "导热系数测定", "热膨胀系数测定", "密度测定", "孔隙率测定", "显微硬度试验",
    "渗碳层深度测定", "脱碳层深度测定", "晶间腐蚀试验", "点腐蚀试验", "应力腐蚀试验",
    "紧固件氢脆试验", "弹簧寿命试验", "轴承寿命试验", "齿轮接触疲劳试验", "链条拉伸试验",
    "钢丝绳破断试验", "螺栓楔负载试验", "螺母保证载荷试验", "垫圈硬度试验", "铆钉剪切试验",
    "胶粘剂拉伸剪切试验", "复合材料层间剪切试验", "塑料弯曲试验", "橡胶撕裂试验", "密封件压缩永久变形试验",
    "过滤器效率试验", "液压阀耐久试验", "泵性能试验", "电机温升试验", "控制器老化试验",
]

DEPARTMENTS = [
    ("LAB01", "力学实验室"), ("LAB02", "可靠性实验室"), ("LAB03", "环境实验室"),
    ("LAB04", "理化实验室"), ("LAB05", "无损检测室"), ("LAB06", "电磁兼容室"),
    ("LAB07", "新能源检测室"), ("LAB08", "整机性能室"),
    ("MKT", "市场经营部"), ("QA", "质量管理部"),
]
LAB_NAMES = dict(DEPARTMENTS)

EQUIP_CATEGORIES = [
    "疲劳试验机", "振动试验台", "环境试验箱", "万能材料试验机",
    "三坐标测量机", "光谱与理化分析仪", "无损探伤设备", "电磁兼容设备",
]
EQUIP_VENDORS = ["中机试验装备", "长春机械研究院", "苏试试验", "东菱振动", "Instron", "MTS", "ESPEC", "蔡司"]
ALARM_TEXTS = ["液压油温超上限", "载荷传感器漂移", "振动台面位移超限", "冷却水流量偏低",
               "真空度下降", "柜门联锁触发", "伺服电机过流", "温控偏差超限"]


def rng(name: str) -> random.Random:
    return random.Random(f"{zj.SEED}:{name}")


def dec(x, places="0.01") -> decimal.Decimal:
    return decimal.Decimal(str(x)).quantize(decimal.Decimal(places), rounding=decimal.ROUND_HALF_UP)


def ts(d: dt.date, hour: int = 8, minute: int = 0) -> dt.datetime:
    return dt.datetime(d.year, d.month, d.day, hour, minute, 0)


def person_name(i: int) -> str:
    return SURNAMES[i % len(SURNAMES)] + GIVEN[(i * 7 + i // len(SURNAMES)) % len(GIVEN)]


# ---------------------------------------------------------------- 内存主数据（供各表引用）
def build_context():
    ctx = {}
    ctx["departments"] = [(c, n, "ST0001", f"主楼{idx + 1}层") for idx, (c, n) in enumerate(DEPARTMENTS)]

    emps = []
    for i in range(1, 121):
        sno = f"ST{i:04d}"
        lab = DEPARTMENTS[(i - 1) % 8][0]
        title = "实验员"
        skill = ["初级", "中级", "高级"][i % 3]
        if sno == "ST0001":
            lab, title, skill = "QA", "实验室主任", "专家"
        elif sno == "ST0008":
            lab, title, skill = "LAB02", "项目负责人", "专家"
        elif sno == "ST0002":
            lab, title, skill = "MKT", "客户经理", "高级"
        elif i % 12 == 2:
            title = "客户经理"
            lab = "MKT"
        elif i % 7 == 0:
            title = "项目负责人"
        elif i % 9 == 0:
            title = "复核员"
        if sno in ("ST0012", "ST0025"):
            lab, title = "LAB01", "高级实验员" if sno == "ST0012" else "实验员"
        if sno == "ST0041":
            lab, title, skill = "LAB02", "高级实验员", "高级"
        if sno == "ST0066":
            lab, title = "LAB01", "设备管理员"
        emps.append((sno, person_name(i), lab, title, dt.date(2016 + i % 9, (i % 12) + 1, (i % 27) + 1),
                     skill, f"ST{(i % 20) + 1:04d}"))
    ctx["employees"] = emps
    ctx["lab_staff"] = [e[0] for e in emps if e[2].startswith("LAB") and e[3] in ("实验员", "高级实验员")]
    ctx["staff_by_lab"] = {lab: [e[0] for e in emps if e[2] == lab and e[3] in ("实验员", "高级实验员")]
                           for lab, _ in DEPARTMENTS[:8]}
    ctx["sales_staff"] = [e[0] for e in emps if e[3] == "客户经理"] or ["ST0002"]
    ctx["reviewers"] = [e[0] for e in emps if e[3] == "复核员"] or ["ST0009"]

    methods = [(f"TM{i:03d}", f"检测方法 {i:03d}", "国家标准", f"V{(i % 4) + 1}.0") for i in range(1, 101)]
    ctx["methods"] = methods

    cats = []
    names = CATALOG_NAMES + EXTRA_CATALOG
    cat_lab = {}
    for i, name in enumerate(names, start=1):
        code = f"TC{i:03d}"
        if i <= 8:
            category, lab = "力学性能", "LAB01"
        elif i <= 16:
            category, lab = "可靠性试验", "LAB02"
        elif i <= 24:
            category, lab = "理化分析", "LAB04"
        elif i <= 32:
            category, lab = "无损检测", "LAB05"
        elif i <= 40:
            category, lab = "环境与电磁兼容", "LAB06" if i >= 37 else "LAB03"
        else:
            category = ["力学性能", "可靠性试验", "理化分析", "无损检测"][i % 4]
            lab = {"力学性能": "LAB01", "可靠性试验": "LAB02", "理化分析": "LAB04", "无损检测": "LAB05"}[category]
        if code == "TC003":
            category, lab = "可靠性试验", "LAB07"
        elif code == "TC012":
            category, lab = "可靠性试验", "LAB02"
        cat_lab[code] = lab
        star = code in zj.STAR_CATALOG_CODES
        price = dec(86000 + (i % 5) * 12000) if star else dec(1800 + (i * 137) % 22000)
        margin = 0.62 if star else (0.08 if i % 17 == 0 else 0.28 + (i % 15) / 100.0)
        cost = dec(float(price) * (1 - margin))
        hours = dec(48 if star else 2 + (i % 20) * 0.5)
        difficulty = "高难度" if star or i % 9 == 0 else ("中等" if i % 3 == 0 else "常规")
        cats.append((i, code, name, category, price, cost, hours, difficulty, f"TM{((i - 1) % 100) + 1:03d}"))
    ctx["catalogs"] = cats
    ctx["cat_by_code"] = {c[1]: c for c in cats}
    ctx["cat_lab"] = cat_lab

    customers = []
    for i in range(1, 301):
        ind = INDUSTRIES[i % len(INDUSTRIES)]
        name = f"{COMPANY_A[i % len(COMPANY_A)]}{ind[:2]}{COMPANY_B[i % len(COMPANY_B)]}{i:03d}有限公司"
        level = "A级" if i % 5 == 0 else ("B级" if i % 2 == 0 else "C级")
        customers.append((i, f"C{i:04d}", name, ind, level, REGIONS[i % len(REGIONS)],
                          f"138{(10000000 + i * 13791) % 100000000:08d}", ts(START + dt.timedelta(days=i * 3), 9, 30)))
    ctx["customers"] = customers

    ecats = [(i, n, i in (1, 2, 4)) for i, n in enumerate(EQUIP_CATEGORIES, start=1)]
    ctx["equip_categories"] = ecats
    spaces = [(f"SP{i:03d}", f"{LAB_NAMES[DEPARTMENTS[(i - 1) % 8][0]]}{((i - 1) // 8) + 1}号场地",
               DEPARTMENTS[(i - 1) % 8][0], LAB_NAMES[DEPARTMENTS[(i - 1) % 8][0]],
               dec(180 + (i % 5) * 120), 8 + (i % 4) * 4) for i in range(1, 21)]
    ctx["spaces"] = spaces

    equips = []
    cat_counts = [40, 30, 35, 30, 20, 20, 15, 10]
    idx = 1
    for cid, cnt in enumerate(cat_counts, start=1):
        for k in range(cnt):
            code = f"EQ{idx:04d}"
            lab = DEPARTMENTS[(idx - 1) % 8][0]
            if code == "TC003" or (cid == 1 and k >= 28):
                lab = "LAB07" if code in zj.BOTTLENECK_EQUIP else lab
            sp = next(s for s in spaces if s[2] == lab)
            old = code in zj.OLD_EQUIP
            bottle = code in zj.BOTTLENECK_EQUIP
            name = f"{EQUIP_CATEGORIES[cid - 1]}{k + 1:02d}号"
            if code == "EQ0066":
                name = "高频疲劳试验机示范机"
            purchase = dt.date(2013 + idx % 4, (idx % 12) + 1, (idx % 27) + 1) if old else dt.date(2019 + idx % 7, (idx % 12) + 1, (idx % 27) + 1)
            status = "停用" if old and idx % 4 == 0 else ("维修中" if old and idx % 3 == 0 else "运行")
            rated = dec(16 if bottle else 8)
            equips.append((idx, code, name, cid, lab, LAB_NAMES[lab], sp[0],
                           f"ZJ-{cid}{100 + k}", EQUIP_VENDORS[idx % len(EQUIP_VENDORS)], purchase,
                           dec(120000 + (idx * 9137) % 1800000), status, rated))
            idx += 1
    ctx["equips"] = equips
    ctx["equips_by_cat"] = {cid: [e for e in equips if e[3] == cid and e[11] != "停用"] for cid in range(1, 9)}
    ctx["catalog_equip_cat"] = {
        "力学性能": [1, 4], "可靠性试验": [1, 2, 3], "理化分析": [5, 6],
        "无损检测": [7], "环境与电磁兼容": [2, 3, 8],
    }

    # 7,200 个项目实例：2023=1500, 2024=1700, 2025=1900, 2026(1-11月)=2100
    projects = []
    pid = 1
    year_quota = [(2023, 1500), (2024, 1700), (2025, 1900), (2026, 2100)]
    star_codes = zj.STAR_CATALOG_CODES
    regular = [c for c in cats if c[1] not in star_codes]
    stars = [c for c in cats if c[1] in star_codes]
    r_cat = rng("proj_cat")
    r_lead = rng("proj_lead")
    for year, quota in year_quota:
        max_month = 11 if year == 2026 else 12
        for k in range(quota):
            month = (k % max_month) + 1
            # 2026 年 6 月、10 月为明星项目集中交付高峰
            if year == 2026 and k % 5 == 0:
                month = 6 if k % 2 == 0 else 10
            cat = stars[k % len(stars)] if k % 4 == 0 else regular[r_cat.randrange(len(regular))]
            pno = f"PJ{str(year)[2:]}{month:02d}{pid:05d}"
            day = (k * 7) % 26 + 1
            sdate = dt.date(year, month, day)
            duration = 45 if cat[1] in star_codes else 15 + (k % 30)
            fdate = min(END, sdate + dt.timedelta(days=duration))
            if cat[1] in star_codes and k % 3 != 0:
                lead = zj.AWARD_STAFF["revenue"]
            else:
                lead = r_lead.choice(ctx["lab_staff"])
            state = "已完成" if fdate < END - dt.timedelta(days=5) else ("进行中" if k % 11 else "已暂停")
            pname = f"{cat[2]}项目{pid:04d}"
            projects.append((pid, pno, pname, cat[0], lead, sdate, fdate if state == "已完成" else None, state))
            pid += 1
    ctx["projects"] = projects
    return ctx


# ---------------------------------------------------------------- 行生成器（严格匹配 schema.rows）
def generate_table(name: str, t: dict, ctx: dict) -> list[tuple]:
    n = t["rows"]
    r = rng(name)
    if name == "department":
        return [(c, lab, "ST0001", loc) for (c, lab), (_, _, _, loc) in zip(DEPARTMENTS, ctx["departments"])]
    if name == "employee":
        return ctx["employees"]
    if name == "test_method":
        return ctx["methods"]
    if name == "test_catalog":
        return ctx["catalogs"]
    if name == "customer":
        return ctx["customers"]
    if name == "equip_category":
        return ctx["equip_categories"]
    if name == "lab_space":
        return ctx["spaces"]
    if name == "equipment":
        return ctx["equips"]

    if name == "customer_contact":
        return [(i, (i - 1) % 300 + 1, person_name(i + 300), ["研发主管", "质量经理", "采购专员", "项目经理"][i % 4],
                 f"139{(20000000 + i * 7919) % 100000000:08d}", f"contact{i}@example.com") for i in range(1, n + 1)]

    if name == "entrust_order":
        projs = ctx["projects"]
        rows = []
        for i in range(1, n + 1):
            p = projs[(i - 1) % len(projs)]
            day_offset = r.randint(0, 10)
            odate = min(END, p[5] + dt.timedelta(days=day_offset))
            status = "已完成" if i % 20 < 16 else ("进行中" if i % 20 < 19 else "已取消")
            req = min(END, odate + dt.timedelta(days=30 + i % 30))
            rows.append((i, f"WT{odate:%y%m%d}{i:05d}", (i * 37) % 300 + 1, p[1], odate, req, status,
                         i % 7 == 0, r.choice(ctx["sales_staff"]), dec(0.85 + (i % 15) / 100.0)))
        return rows

    if name == "entrust_item":
        cats = ctx["catalogs"]
        rows = []
        for i in range(1, n + 1):
            oid = (i - 1) // 5 + 1
            cat = cats[r.randrange(len(cats))]
            qty = 1 + i % 4
            rows.append((i, oid, cat[0], qty, dec(cat[4] * qty), dec(cat[5] * qty)))
        return rows

    if name == "quotation":
        rows = []
        for i in range(1, n + 1):
            oid = i
            amt = dec(15000 + (i * 3571) % 450000)
            rows.append((i, f"BJ{2026}{i:07d}", oid, amt, dec(0.85 + (i % 15) / 100.0),
                         r.choice(ctx["sales_staff"]), ts(START + dt.timedelta(days=i % DAYS), 10, 15)))
        return rows

    if name == "contract":
        rows = []
        for i in range(1, n + 1):
            p = ctx["projects"][i - 1]
            rows.append((i, f"HT{p[1]}", p[1], (i * 37) % 300 + 1, dec(120000 + (i * 7919) % 900000),
                         p[5], ["月结30天", "月结60天", "验收后付款", "预付款50%"][i % 4]))
        return rows

    if name == "settlement_bill":
        cats_by_id = {c[0]: c for c in ctx["catalogs"]}
        rows = []
        for i in range(1, n + 1):
            p = ctx["projects"][(i - 1) % len(ctx["projects"])]
            cat = cats_by_id[p[3]]
            odate = min(END, p[5] + dt.timedelta(days=(i % 10)))
            bdate = min(END, odate + dt.timedelta(days=15 + i % 45))
            # 明星项目单价高、订单权重高；6 月与 10 月集中确认营收
            base = float(cat[4]) * (1.0 if cat[1] in zj.STAR_CATALOG_CODES else 0.45)
            rev = dec(base * (0.9 + (i % 25) / 100.0))
            margin = 0.62 if cat[1] in zj.STAR_CATALOG_CODES else (0.06 if cat[0] % 17 == 0 else 0.26 + (cat[0] % 16) / 100.0)
            cost = dec(float(rev) * (1 - margin))
            status = ["已收款", "已收款", "部分收款", "已开票"][i % 4]
            recv = rev if status == "已收款" else (dec(float(rev) * 0.6) if status == "部分收款" else dec(0))
            rows.append((i, f"JS{bdate:%y%m}{i:06d}", i, p[1], (i * 37) % 300 + 1, bdate, rev, cost, recv, status))
        return rows

    if name == "sample_receive":
        rows = []
        for i in range(1, n + 1):
            d = START + dt.timedelta(days=i % DAYS)
            rows.append((i, f"YP{d:%y%m}{i:06d}", ((i - 1) % 180000) // 5 + 1, (i - 1) % 180000 + 1,
                         (i * 13) % 80 + 1, f"检测样品{i:06d}", ts(d, 9, i % 60),
                         r.choice(ctx["lab_staff"]), "已接收"))
        return rows

    if name == "sample_transfer":
        labs = [d[0] for d in DEPARTMENTS[:8]]
        rows = []
        for i in range(1, n + 1):
            sid = ((i - 1) % 180000) + 1
            d = START + dt.timedelta(days=sid % DAYS)
            rows.append((i, f"YP{d:%y%m}{sid:06d}", labs[i % 8], labs[(i + 1) % 8],
                         ts(d, 11, i % 60), r.choice(ctx["lab_staff"])))
        return rows

    if name == "sample_retention":
        rows = []
        for i in range(1, n + 1):
            sid = ((i * 5 - 1) % 180000) + 1
            d = START + dt.timedelta(days=sid % DAYS)
            rows.append((i, f"YP{d:%y%m}{sid:06d}", f"留样柜{i % 24 + 1:02d}",
                         END + dt.timedelta(days=90 + i % 365), i % 9 == 0))
        return rows

    if name == "test_project":
        return ctx["projects"]

    if name == "lab_task":
        projs = ctx["projects"]
        cat_by_id = {c[0]: c for c in ctx["catalogs"]}
        rows = []
        for i in range(1, n + 1):
            p = projs[(i - 1) % len(projs)]
            cat = cat_by_id[p[3]]
            lab = ctx["cat_lab"][cat[1]]
            pool = ctx["staff_by_lab"].get(lab) or ctx["lab_staff"]
            sdate = p[5]
            fdate = min(END, sdate + dt.timedelta(days=r.randint(1, 25)))
            done = i % 10 < 7 or (i % 10 == 7 and fdate < END - dt.timedelta(days=10))
            state = "已完成" if done else ("已复核" if i % 10 == 7 else ("在检" if i % 10 == 8 else "待检"))
            if state == "已完成" and i % 14 == 0:
                state = "已复核"
            # 按检测项目所属实验室派工，明星员工在本实验室承担加权任务
            if lab == "LAB02" and cat[7] == "高难度" and i % 5 < 2:
                assignee = zj.AWARD_STAFF["breakthrough"]
            elif lab == "LAB01" and i % 9 == 0:
                assignee = zj.AWARD_STAFF["efficiency"]
            elif lab == "LAB01" and i % 7 == 0:
                assignee = zj.AWARD_STAFF["quality"]
            else:
                assignee = r.choice(pool)
            if assignee == zj.AWARD_STAFF["quality"]:
                fp = r.random() < 0.996
            elif assignee == zj.AWARD_STAFF["breakthrough"] and cat[7] == "高难度":
                fp = r.random() < 0.96
            else:
                fp = r.random() < (0.80 if cat[7] == "高难度" else 0.93)
            equip_cat = r.choice(ctx["catalog_equip_cat"][cat[3]])
            eq_pool = [e for e in ctx["equips_by_cat"][equip_cat] if e[4] == lab] or ctx["equips_by_cat"][equip_cat]
            equip = r.choice(eq_pool)
            if equip[1] in zj.OLD_EQUIP:
                fp = fp and (r.random() < 0.7)
            sample_idx = ((i - 1) % 180000) + 1
            sd = START + dt.timedelta(days=sample_idx % DAYS)
            sample_no = f"YP{sd:%y%m}{sample_idx:06d}"
            rows.append((i, f"RW{fdate:%y%m}{i:06d}", p[1], sample_no, cat[0], equip[1], assignee,
                         cat[8], state, fp, ts(sdate, 8, 30), ts(fdate, 16, 30) if done else None))
        return rows

    if name == "task_assignment":
        return [(i, i, r.choice(ctx["lab_staff"]), "ST0001",
                 ts(START + dt.timedelta(days=i % DAYS), 8, 0),
                 ts(START + dt.timedelta(days=i % DAYS + 7), 18, 0)) for i in range(1, n + 1)]

    if name in ("raw_record", "result_review"):
        rows = []
        for i in range(1, n + 1):
            tid = (i - 1) * 4 // 3 + 1
            d = START + dt.timedelta(days=(i * 3) % DAYS)
            if name == "raw_record":
                rows.append((i, tid, f"EQ{(i % 200) + 1:04d}", dec(20 + (i % 80) / 10.0),
                             dec(45 + (i % 200) / 10.0), ts(d, 14, 0), "试验过程平稳，数据有效"))
            else:
                rows.append((i, tid, r.choice(ctx["reviewers"]),
                             "退回重测" if i % 25 == 0 else "通过", ts(d, 17, 0)))
        return rows

    if name == "lab_result":
        rows = []
        params = ["抗拉强度", "屈服强度", "断后伸长率", "位移幅值", "振动加速度", "绝缘电阻", "硬度值", "频率响应"]
        for i in range(1, n + 1):
            tid = (i - 1) // 5 + 1
            ok = (i * 7) % 100 < 95
            low, high = dec(100), dec(200)
            val = dec(r.uniform(102, 198) if ok else r.choice([r.uniform(85, 99), r.uniform(201, 215)]), "0.0001")
            rows.append((i, tid, params[i % len(params)], val, low, high, ok,
                         ts(START + dt.timedelta(days=(i // 3) % DAYS), 10 + i % 8, i % 60)))
        return rows

    if name == "report_draft":
        return [(i, f"BG{2026}{i:07d}", ctx["projects"][(i - 1) % 7200][1], r.choice(ctx["lab_staff"]),
                 ts(START + dt.timedelta(days=i % DAYS), 15, 0)) for i in range(1, n + 1)]
    if name == "report_approve":
        return [(i, f"BG2026{i:07d}", r.choice(ctx["reviewers"]), ts(START + dt.timedelta(days=i % DAYS), 16, 30),
                 "不合格" if i % 19 == 0 else "合格") for i in range(1, n + 1)]
    if name == "report_delivery":
        return [(i, f"BG2026{i:07d}", ts(START + dt.timedelta(days=i % DAYS), 17, 0),
                 i % 11 != 0, ["电子签章", "纸质邮寄", "现场领取"][i % 3]) for i in range(1, n + 1)]

    if name == "staff_cert":
        certs = ["无损检测UT二级", "理化检验上岗证", "CNAS内审员", "特种设备检验员"]
        return [(i, f"ST{(i % 120) + 1:04d}", certs[i % 4], dt.date(2022 + i % 4, (i % 12) + 1, 15),
                 dt.date(2027 + i % 3, (i % 12) + 1, 15)) for i in range(1, n + 1)]

    if name == "staff_workhour":
        workdays = [(START + dt.timedelta(days=day), e[0])
                    for day in range(DAYS)
                    for e in ctx["employees"]
                    if (START + dt.timedelta(days=day)).weekday() < 5 or e[0] == zj.AWARD_STAFF["efficiency"]]
        rows = []
        for i in range(1, n + 1):
            d, sno = workdays[(i - 1) % len(workdays)]
            proj = ctx["projects"][(i * 7) % 7200][1]
            if sno == zj.AWARD_STAFF["efficiency"]:
                h, ot = dec(9.5), dec(2.5 + (i % 10) / 10.0)
            else:
                h, ot = dec(7.0 + (i % 16) / 10.0), dec((i % 15) / 10.0)
            rows.append((i, sno, d, proj, h, ot))
        return rows

    if name == "method_version":
        return [(i, f"TM{((i - 1) % 100) + 1:03d}", f"V{(i % 4) + 1}.0",
                 dt.date(2023 + i % 4, (i % 12) + 1, 1), "ST0001") for i in range(1, n + 1)]

    if name == "reagent_lot":
        reagents = ["液压油", "电阻应变片", "超声耦合剂", "盐雾试验试剂", "金相砂轮片", "传感器线缆"]
        return [(i, reagents[i % 6], f"HG{2025}{i:06d}", END + dt.timedelta(days=180 + i % 500),
                 dec(50 + (i * 37) % 2000)) for i in range(1, n + 1)]

    if name == "consumable_usage":
        return [(i, (i * 5) % 400000 + 1, (i % 600) + 1, dec(1 + i % 10), ts(START + dt.timedelta(days=i % DAYS), 9, 0),
                 f"ST{(i % 120) + 1:04d}") for i in range(1, n + 1)]

    if name == "oos_record":
        causes = ["设备漂移", "设备漂移", "操作失误", "样品异常", "环境波动"]
        pool = [s for s in ctx["lab_staff"] if s not in (zj.AWARD_STAFF["quality"], zj.AWARD_STAFF["revenue"])]
        rows = []
        for i in range(1, n + 1):
            assignee = pool[i % len(pool)]
            d = START + dt.timedelta(days=(i * 7) % DAYS)
            rows.append((i, f"OOS{d:%y}{i:06d}", (i * 47) % 400000 + 1, f"EQ{(i % 200) + 1:04d}",
                         assignee, ["轻微", "主要", "严重"][i % 3], causes[i % len(causes)],
                         ts(d, 14, 20), None if i % 6 == 0 else ts(min(END, d + dt.timedelta(days=5)), 16, 0)))
        return rows

    if name == "quality_complaint":
        types = ["报告超期", "数据异议", "服务态度", "样品损坏"]
        rows = []
        for i in range(1, n + 1):
            oid = (i * 13) % 36000 + 1
            od = START + dt.timedelta(days=oid % DAYS)
            rows.append((i, f"WT{od:%y%m%d}{oid:05d}", types[i % 4],
                         ts(START + dt.timedelta(days=i % DAYS), 10, 0), i % 8 != 0))
        return rows
    if name == "internal_audit":
        return [(i, f"NS{2026}{i:05d}", DEPARTMENTS[i % 10][0], dt.date(2023 + i % 4, (i % 12) + 1, 20),
                 i % 5, "ST0001") for i in range(1, n + 1)]
    if name == "capa_action":
        return [(i, (i - 1) % 240 + 1, "完善作业指导书并开展专项培训", f"ST{(i % 120) + 1:04d}",
                 END + dt.timedelta(days=30 + i % 90), ["已完成", "进行中", "逾期"][i % 3]) for i in range(1, n + 1)]
    if name == "kb_sop_doc":
        return [(i, f"SOP-{i:04d}", f"{EQUIP_CATEGORIES[i % 8]}标准操作规程", EQUIP_CATEGORIES[i % 8],
                 f"V{(i % 3) + 1}.0", dt.date(2025, (i % 12) + 1, 1)) for i in range(1, n + 1)]
    if name == "kb_standard_doc":
        return [(i, f"TM{(i % 100) + 1:03d}", f"GB/T {20000 + i}-2024", f"检测方法标准 {i:03d}", 2022 + i % 5)
                for i in range(1, n + 1)]
    if name == "metric_dict":
        rows = [
            ("zj_revenue", "营业收入", "已确认结算账单的不含税营收合计", "市场经营部"),
            ("zj_gross_profit", "项目毛利", "不含税营收 − 检测成本", "市场经营部"),
            ("zj_first_pass_rate", "实验一次成功率", "一次通过的实验任务数 ÷ 已完成实验任务数", "质量管理部"),
            ("zj_equip_utilization", "设备开机率", "设备实际运行机时 ÷ 排程可用机时", "设备管理部"),
            ("zj_space_utilization", "空间利用率", "场地已占用面积工时 ÷ 可用面积工时", "综合管理部"),
        ]
        return [(c, n, f, d, dt.date(2026, 1, 1)) for c, n, f, d in rows[:n]]
    if name == "award_rule":
        rules = [
            ("质量之星", "实验一次通过率 ≥99% 且年度零 OOS 异常", 0.30),
            ("效率之星", "年度有效工时、加班攻关与完成项目数综合排名前 3", 0.25),
            ("创收之星", "负责测试项目的营业收入与毛利贡献前 3", 0.25),
            ("技术突破之星", "高难度检测项目一次通过率与新方法开发贡献", 0.10),
            ("设备守护之星", "负责片区设备完好率、校准合格率与故障停机时长", 0.10),
        ]
        return [(i, a, desc, w, 2026) for i, (a, desc, w) in enumerate(rules, start=1)][:n]

    # ================= PG 设备与空间 =================
    if name == "equip_booking":
        rows = []
        for i in range(1, n + 1):
            d = SCHED_START + dt.timedelta(days=i % SCHED_DAYS)
            rows.append((i, f"EQ{(i % 200) + 1:04d}", ctx["projects"][i % 7200][1], r.choice(ctx["lab_staff"]),
                         ts(d, 8, 0), ts(d, 18, 0), "已完成" if i % 9 else "已取消"))
        return rows

    if name == "equip_schedule":
        rows = []
        sid = 1
        for day in range(SCHED_DAYS):
            d = SCHED_START + dt.timedelta(days=day)
            for e in ctx["equips"]:
                avail = dec(0) if e[11] == "停用" else e[12]
                rows.append((sid, e[1], d, "白班", zj.AWARD_STAFF["guardian"] if e[1] == "EQ0066" else "ST0025",
                             avail))
                sid += 1
        return rows[:n]

    if name == "equip_power_log":
        rows = []
        pid = 1
        for day in range(SCHED_DAYS):
            d = SCHED_START + dt.timedelta(days=day)
            for e in ctx["equips"]:
                if e[11] == "停用" or pid > n:
                    continue
                rows.append((pid, e[1], ts(d, 7, 50), ts(d, 17, 30), "ST0025"))
                pid += 1
                if pid <= n:
                    rows.append((pid, e[1], ts(d, 18, 0), ts(d, 22, 0), "ST0025"))
                    pid += 1
        return rows

    if name == "equip_run_log":
        active = [e for e in ctx["equips"] if e[11] != "停用"]
        rows = []
        rid = 1
        for day in range(SCHED_DAYS):
            d = SCHED_START + dt.timedelta(days=day)
            seasonal = 1.12 if d.month in (6, 10) else (0.65 if d.month in (1, 2) else 1.0)
            for e in active:
                code = e[1]
                if code in zj.BOTTLENECK_EQUIP:
                    util = 0.88
                elif code in zj.OLD_EQUIP:
                    util = 0.10
                elif code == "EQ0066":
                    util = 0.72
                else:
                    util = 0.42 + (int(code[2:]) % 24) / 100.0
                day_hours = float(e[12]) * min(0.97, util * seasonal * (0.9 + (day % 20) / 100.0))
                for seg in range(5):
                    proj = ctx["projects"][(day * 200 + int(code[2:]) + seg * 37) % 7200]
                    rh = dec(day_hours / 5.0)
                    idle = dec(max(0.0, (float(e[12]) - day_hours) / 5.0))
                    rows.append((rid, code, proj[1], f"RW{d:%y%m}{(rid % 400000) + 1:06d}", d,
                                 rh, idle, dec(0.65 + ((rid + seg) % 30) / 100.0)))
                    rid += 1
        return rows

    if name == "equip_status_log":
        pairs = [("运行", "维修中", "定期保养"), ("维修中", "运行", "维修完成验收"),
                 ("运行", "停用", "设备老化停用"), ("停用", "运行", "大修后重新启用")]
        return [(i, f"EQ{(i % 200) + 1:04d}", a, b, ts(START + dt.timedelta(days=i * 5 % DAYS), 9, 0), why)
                for i, (a, b, why) in enumerate([pairs[j % 4] for j in range(n)], start=1)]

    if name == "equip_alarm":
        rows = []
        for i in range(1, n + 1):
            eq = zj.OLD_EQUIP[i % len(zj.OLD_EQUIP)] if i % 2 == 0 else f"EQ{(i * 7) % 200 + 1:04d}"
            if eq == "EQ0066":
                eq = "EQ0070"
            d = START + dt.timedelta(days=(i * 3) % DAYS)
            rows.append((i, eq, 3 if eq in zj.OLD_EQUIP else (i % 3) + 1, ALARM_TEXTS[i % len(ALARM_TEXTS)],
                         ts(d, 6 + i % 16, i % 60), None if i % 5 == 0 else zj.AWARD_STAFF["guardian"]))
        return rows

    if name == "maint_order":
        rows = []
        for i in range(1, n + 1):
            eq = zj.OLD_EQUIP[i % len(zj.OLD_EQUIP)] if i % 3 == 0 else f"EQ{(i * 11) % 200 + 1:04d}"
            if eq == "EQ0066":
                eq = "EQ0071"
            d = START + dt.timedelta(days=(i * 9) % DAYS)
            rows.append((f"WX{d:%y%m}{i:05d}", eq, "故障维修" if i % 3 else "预防保养", ts(d, 8, 30),
                         ts(min(END, d + dt.timedelta(days=1 + i % 4))), dec(4 + i % 40),
                         dec(300 + (i * 131) % 25000), zj.AWARD_STAFF["guardian"] if eq == "EQ0066" else "ST0066"))
        return rows

    if name == "calib_record":
        rows = []
        for i in range(1, n + 1):
            eq = f"EQ{((i - 1) % 200) + 1:04d}"
            cd = dt.date(2024 + i % 3, (i % 12) + 1, (i % 27) + 1)
            res = "合格" if eq == "EQ0066" or i % 13 else ("限用" if i % 2 else "不合格")
            rows.append((i, eq, cd, dt.date(cd.year + 1, cd.month, cd.day),
                         ["省计量科学研究院", "市计量测试所", "中国计量科学研究院"][i % 3], res, f"JL{cd:%Y}{i:06d}"))
        return rows

    if name == "space_usage_log":
        rows = []
        uid = 1
        active = [e for e in ctx["equips"] if e[11] != "停用"]
        for day in range(SCHED_DAYS):
            d = SCHED_START + dt.timedelta(days=day)
            for k in range(6):
                sp = ctx["spaces"][(day * 6 + k) % 20]
                eq = active[(day * 6 + k) % len(active)]
                avail = dec(float(sp[4]) * 24)
                occ = dec(float(sp[4]) * (8 + (day + k) % 14))
                rows.append((uid, sp[0], eq[1], d, occ, avail))
                uid += 1
        return rows

    raise ValueError(f"未实现表 {name} 的生成器")


# ---------------------------------------------------------------- 达梦写入（disql DDL + dmfldr 直装）
def disql(sql: str) -> str:
    r = subprocess.run(
        ["docker", "exec", "-i", DM_CONTAINER, "bash", "-lc",
         "export LD_LIBRARY_PATH=/home/dmdba/dmdbms/bin:$LD_LIBRARY_PATH;"
         f" exec /home/dmdba/dmdbms/bin/disql -S SYSDBA/{DM_PW}@127.0.0.1:5236"],
        input=(sql + "\nEXIT;\n").encode("gbk"), capture_output=True)
    out = (r.stdout + r.stderr).decode("gbk", "replace")
    if r.returncode != 0 or re.search(r"\[-\d+\]", out) or "错误" in out:
        raise RuntimeError("达梦执行失败:\n" + out[-2500:])
    return out


def dm_existing() -> set[str]:
    out = disql(f"SELECT 'HAS_' || TABLE_NAME FROM ALL_TABLES WHERE OWNER = '{zj.DM_SCHEMA}';")
    return {p[4:] for ln in out.splitlines() for p in ln.split() if p.startswith("HAS_")}


def dmfldr_load(table_name: str, file_path: str, remote_dir: str):
    subprocess.run(["docker", "cp", file_path, f"{DM_CONTAINER}:{remote_dir}/{table_name}.txt"], check=True,
                   stdout=subprocess.DEVNULL)
    ctl = (f"LOAD DATA\nINFILE '{remote_dir}/{table_name}.txt'\nINTO TABLE \"{zj.DM_SCHEMA}\".\"{table_name}\"\n"
           "FIELDS TERMINATED BY '|'\n(\n  " +
           ", ".join(f'"{c["name"]}"' for c in next(t for t in zj.LIMS_TABLES if t["table"] == table_name)["cols"]) +
           "\n)\n")
    subprocess.run(["docker", "exec", "-i", DM_CONTAINER, "bash", "-lc",
                    f"rm -f {remote_dir}/{table_name}.bad; cat > {remote_dir}/{table_name}.ctl"],
                   input=ctl.encode("utf-8"), check=True)
    r = subprocess.run([
        "docker", "exec", "-e", "LD_LIBRARY_PATH=/home/dmdba/dmdbms/bin:/home/dmdba/dmdbms/drivers/fldr",
        DM_CONTAINER, "/home/dmdba/dmdbms/bin/dmfldr",
        f"SYSDBA/{DM_PW}@127.0.0.1:5236",
        f"CONTROL='{remote_dir}/{table_name}.ctl'",
        f"LOG='{remote_dir}/{table_name}.log'",
        f"BADFILE='{remote_dir}/{table_name}.bad'",
        "CHARACTER_CODE='UTF-8'", "NULL_MODE=TRUE", "DIRECT=TRUE", "ROWS=50000",
    ], capture_output=True)
    out = (r.stdout + r.stderr).decode("gbk", "replace")
    if r.returncode != 0 or "0 rows not loaded due to data error" not in out or "0 rows not loaded due to data format error" not in out:
        raise RuntimeError(f"dmfldr 装载 {table_name} 失败:\n{out[-1500:]}")
    m = re.search(r"(\d+) rows loaded success", out)
    return int(m.group(1)) if m else 0


def seed_dameng(tables, ctx, force: bool):
    existing = dm_existing()
    users = {p[2:] for ln in disql("SELECT 'U_' || USERNAME FROM DBA_USERS;").splitlines() for p in ln.split()
             if p.startswith("U_")}
    if zj.DM_SCHEMA not in users:
        disql(f'CREATE USER "{zj.DM_SCHEMA}" IDENTIFIED BY "Zjdemo2026";\nGRANT "PUBLIC" TO "{zj.DM_SCHEMA}";\nCOMMIT;')
    made = skipped = total_rows = 0
    with tempfile.TemporaryDirectory(prefix="zj_dm_") as tmp:
        subprocess.run(["docker", "exec", DM_CONTAINER, "mkdir", "-p", "/tmp/zj_load"], check=True)
        for t in tables:
            name = t["table"]
            spec = zj.ir_of(t, zj.DM_SCHEMA)
            stmts = ddl_apply.plan(spec, "dameng")["statements"]
            if name in existing and not force:
                skipped += 1
                continue
            if name in existing and force:
                disql(f'DROP TABLE "{zj.DM_SCHEMA}"."{name}";')
            pre = [s + ";" for s in stmts if not s.lstrip().upper().startswith("CREATE INDEX")]
            post = [s + ";" for s in stmts if s.lstrip().upper().startswith("CREATE INDEX")]
            disql("\n".join(pre + ["COMMIT;"]))
            t0 = time.monotonic()
            rows = generate_table(name, t, ctx)
            fpath = os.path.join(tmp, f"{name}.txt")
            with open(fpath, "w", encoding="utf-8", newline="\n") as f:
                for row in rows:
                    f.write("|".join(dm_text(v) for v in row) + "\n")
            loaded = dmfldr_load(name, fpath, "/tmp/zj_load")
            if post:
                disql("\n".join(post + ["COMMIT;"]))
            if loaded != len(rows):
                raise RuntimeError(f"{name}: 装载 {loaded} 行 != 生成 {len(rows)} 行")
            total_rows += loaded
            made += 1
            print(f"    [达梦] {name:<22} {loaded:>9,} 行  ({time.monotonic() - t0:.1f}s)", flush=True)
    grants = [f'GRANT SELECT ON "{zj.DM_SCHEMA}"."{t["table"]}" TO "askdata_ro";' for t in tables]
    disql("\n".join(grants + ["COMMIT;"]))
    return made, skipped, total_rows


def dm_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, dt.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, dt.date):
        return v.strftime("%Y-%m-%d")
    return str(v).replace("|", "/").replace("\n", " ").replace("\r", " ")


# ---------------------------------------------------------------- PG 写入（COPY）
def seed_pg(tables, ctx, force: bool):
    import psycopg2
    conn = psycopg2.connect(**PG_CFG)
    conn.autocommit = False
    made = skipped = total_rows = 0
    try:
        with conn.cursor() as cur:
            cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{zj.PG_SCHEMA}"')
            cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = %s", (zj.PG_SCHEMA,))
            existing = {r[0] for r in cur.fetchall()}
            for t in tables:
                name = t["table"]
                if name in existing and not force:
                    skipped += 1
                    continue
                if name in existing and force:
                    cur.execute(f'DROP TABLE "{zj.PG_SCHEMA}"."{name}" CASCADE')
                stmts = ddl_apply.plan(zj.ir_of(t, zj.PG_SCHEMA), "postgresql")["statements"]
                pre = [s for s in stmts if not s.lstrip().upper().startswith("CREATE INDEX")]
                post = [s for s in stmts if s.lstrip().upper().startswith("CREATE INDEX")]
                for s in pre:
                    cur.execute(s)
                t0 = time.monotonic()
                rows = generate_table(name, t, ctx)
                cols = ", ".join(dd.quote(c["name"], "postgresql") for c in t["cols"])
                buf = io.StringIO()
                for row in rows:
                    buf.write("\t".join(pg_text(v) for v in row) + "\n")
                buf.seek(0)
                cur.copy_expert(f'COPY "{zj.PG_SCHEMA}"."{name}" ({cols}) FROM STDIN WITH (FORMAT text)', buf)
                for s in post:
                    cur.execute(s)
                conn.commit()
                total_rows += len(rows)
                made += 1
                print(f"    [PG]   {name:<22} {len(rows):>9,} 行  ({time.monotonic() - t0:.1f}s)", flush=True)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return made, skipped, total_rows


def pg_text(v) -> str:
    if v is None:
        return r"\N"
    if isinstance(v, bool):
        return "t" if v else "f"
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat(sep=" ") if isinstance(v, dt.datetime) else v.isoformat()
    return str(v).replace("\\", "\\\\").replace("\t", " ").replace("\n", " ")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["lims", "eam"])
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    t0 = time.monotonic()
    print("构建中机实验主数据上下文...", flush=True)
    ctx = build_context()
    targets = [args.only] if args.only else ["lims", "eam"]
    for code in targets:
        tables = zj.SCHEMA_BY_SOURCE[code]
        expect = sum(t["rows"] for t in tables)
        print(f"==> 装载 {code} ({len(tables)} 张表, 目标 {expect:,} 行)", flush=True)
        made, skipped, written = seed_dameng(tables, ctx, args.force) if code == "lims" else seed_pg(tables, ctx, args.force)
        print(f"    {code}: 新建 {made} 张 / 跳过 {skipped} 张 / 本次写入 {written:,} 行", flush=True)
    print(f"完成, 耗时 {time.monotonic() - t0:.1f}s")


if __name__ == "__main__":
    main()
