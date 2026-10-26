#!/usr/bin/env python3
"""
示例药业 Demo 数据生成器 (确定性, 仅依赖标准库)

    python3 demo/generate.py            # 输出到 demo/out/
    python3 demo/generate.py --out DIR

生成:
    erp_data.sql   -> 加载到 PostgreSQL demo_erp (先执行 erp_schema.sql)
    mes_data.sql   -> 加载到 MySQL demo_mes     (先执行 mes_schema.sql)
    qms_data.sql   -> 加载到 PostgreSQL demo_qms (先执行 qms_schema.sql)

数据区间 2025-01-01 ~ 2026-09-22, 验收基准日 as_of = 2026-09-23。
同一 SEED 在任意机器上生成完全相同的数据, 验收用例的黄金 SQL 结果因此可复现。
"""
import argparse
import datetime as dt
import os
import random
from decimal import Decimal, ROUND_HALF_UP

SEED = 20260923
START = dt.date(2025, 1, 1)
END = dt.date(2026, 9, 22)          # 含
TARGET_END = dt.date(2026, 12, 1)   # 目标覆盖到年底

R = random.Random(SEED)


def money(x):
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def daterange(a, b):
    d = a
    while d <= b:
        yield d
        d += dt.timedelta(days=1)


# ---------------------------------------------------------------- 主数据
REGIONS = [
    (1, "华东大区", "周立新", 0.32, {"浙江": ["杭州", "宁波", "温州"], "江苏": ["南京", "苏州", "无锡"], "上海": ["上海"], "安徽": ["合肥"]}),
    (2, "华南大区", "陈嘉怡", 0.22, {"广东": ["广州", "深圳", "佛山", "东莞"], "福建": ["福州", "厦门"], "广西": ["南宁"]}),
    (3, "华北大区", "王建国", 0.18, {"北京": ["北京"], "天津": ["天津"], "河北": ["石家庄", "保定"], "山东": ["济南", "青岛"]}),
    (4, "华中大区", "刘思远", 0.15, {"湖北": ["武汉", "宜昌"], "湖南": ["长沙", "株洲"], "河南": ["郑州", "洛阳"]}),
    (5, "西南大区", "杨雪", 0.13, {"四川": ["成都", "绵阳"], "重庆": ["重庆"], "云南": ["昆明"], "贵州": ["贵阳"]}),
]

CATEGORIES = [(1, "感冒类"), (2, "消化类"), (3, "皮肤类"), (4, "心脑血管类")]

# product_id, code, name, category_id, spec, is_otc, list_price, std_cost, dosage_form
PRODUCTS = [
    (101, "KN-GM-01", "康宁感冒灵颗粒", 1, "10g*9袋", True, 14.50, 4.10, "颗粒剂"),
    (102, "KN-GM-02", "康宁复方感冒片", 1, "0.3g*24片", True, 9.80, 2.60, "片剂"),
    (103, "KN-GM-03", "康宁小儿感冒颗粒", 1, "6g*10袋", True, 18.00, 5.20, "颗粒剂"),
    (201, "KN-XH-01", "康宁胃泰颗粒", 2, "5g*12袋", True, 22.00, 6.30, "颗粒剂"),
    (202, "KN-XH-02", "康宁健胃消食片", 2, "0.8g*32片", True, 12.50, 3.40, "片剂"),
    (301, "KN-PF-01", "康宁皮炎平软膏", 3, "20g", True, 11.00, 2.90, "软膏剂"),
    (302, "KN-PF-02", "康宁湿疹膏", 3, "15g", True, 16.00, 4.80, "软膏剂"),
    (401, "KN-XN-01", "康宁参芪胶囊", 4, "0.5g*36粒", False, 48.00, 12.50, "胶囊剂"),
    (402, "KN-XN-02", "康宁丹参片", 4, "0.3g*60片", False, 26.00, 7.10, "片剂"),
]
PROD = {p[0]: p for p in PRODUCTS}

# 客户类型: 权重, 单行数量区间, 各产品线偏好
CUSTOMER_TYPES = {
    "等级医院": (0.18, (40, 400), {1: 0.8, 2: 0.9, 3: 0.7, 4: 2.6}),
    "基层医疗": (0.22, (20, 150), {1: 1.2, 2: 1.0, 3: 0.8, 4: 1.4}),
    "连锁药店": (0.25, (80, 600), {1: 1.6, 2: 1.2, 3: 1.2, 4: 0.5}),
    "单体药店": (0.25, (10, 80), {1: 1.6, 2: 1.1, 3: 1.2, 4: 0.3}),
    "医药商业": (0.10, (500, 3000), {1: 1.3, 2: 1.0, 3: 1.0, 4: 1.0}),
}
CHAIN_BRANDS = ["益丰", "老百姓", "一心堂", "大参林", "海王星辰", "国大"]
SINGLE_NAMES = ["仁和", "同济", "康泰", "百姓", "惠民", "福寿", "永安", "济世"]
TRADER_NAMES = ["医药", "药业", "医药物流"]

SURNAMES = list("王李张刘陈杨黄赵吴周徐孙马朱胡郭何林罗高")
GIVEN = ["伟", "芳", "娜", "敏", "静", "磊", "强", "军", "洋", "勇", "艳", "杰", "涛", "明", "超", "霞", "平", "刚", "婷", "鑫"]


def month_start(d):
    return d.replace(day=1)


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    return dt.date(d.year + y, m + 1, 1)


def seasonal(category_id, d):
    """感冒类冬春高峰, 皮肤类夏季高峰。"""
    m = d.month
    if category_id == 1:
        return {1: 1.8, 2: 1.5, 3: 1.2, 4: 0.9, 5: 0.7, 6: 0.6, 7: 0.6, 8: 0.7, 9: 0.9, 10: 1.1, 11: 1.4, 12: 1.9}[m]
    if category_id == 3:
        return {1: 0.6, 2: 0.6, 3: 0.8, 4: 1.0, 5: 1.3, 6: 1.6, 7: 1.8, 8: 1.7, 9: 1.2, 10: 0.9, 11: 0.7, 12: 0.6}[m]
    return 1.0


def build_master():
    regions, customers, reps = [], [], []
    cid = 1000
    used_names = set()
    for rid, rname, mgr, w, provs in REGIONS:
        regions.append((rid, rname, mgr))
        n_cust = int(420 * w)
        cities = [(p, c) for p, cs in provs.items() for c in cs]
        for i in range(n_cust):
            ctype = R.choices(list(CUSTOMER_TYPES), weights=[v[0] for v in CUSTOMER_TYPES.values()])[0]
            prov, city = R.choice(cities)
            level = None
            for _ in range(50):
                if ctype == "等级医院":
                    level = R.choices(["三级", "二级", "一级"], weights=[3, 5, 2])[0]
                    name = f"{city}市第{R.randint(1, 9)}人民医院" if level != "三级" else f"{city}{R.choice(['中心', '中医', '妇幼', '第一'])}医院"
                elif ctype == "基层医疗":
                    name = f"{city}{R.choice(['东城', '西城', '南湖', '北苑', '新区', '高新', '滨江', '城关'])}社区卫生服务中心"
                elif ctype == "连锁药店":
                    name = f"{R.choice(CHAIN_BRANDS)}大药房({city}{R.randint(1, 99)}号店)"
                elif ctype == "单体药店":
                    name = f"{city}{R.choice(SINGLE_NAMES)}药店"
                else:
                    name = f"{prov}{R.choice(['恒信', '华康', '国润', '瑞达', '联合'])}{R.choice(TRADER_NAMES)}有限公司"
                if name not in used_names:
                    break
                name = None
            if name is None:
                name = f"{city}{ctype}{cid}"
            used_names.add(name)
            customers.append((cid, name, ctype, level, prov, city, rid, START - dt.timedelta(days=R.randint(30, 2000))))
            cid += 1

    rep_id = 1
    used_rep = set()
    for rid, rname, mgr, w, _ in REGIONS:
        for i in range(max(4, int(30 * w))):
            if rid == 1 and i == 0:
                name = "张伟"                    # 验收用例中的行级权限用户 zhangwei
            else:
                while True:
                    name = R.choice(SURNAMES) + R.choice(GIVEN) + (R.choice(GIVEN) if R.random() < 0.5 else "")
                    if name not in used_rep and name != "张伟":
                        break
            used_rep.add(name)
            reps.append((rep_id, name, rid, START - dt.timedelta(days=R.randint(100, 3000))))
            rep_id += 1
    return regions, customers, reps


def build_sales(customers, reps):
    orders, lines, returns = [], [], []
    reps_by_region = {}
    for r in reps:
        reps_by_region.setdefault(r[2], []).append(r[0])
    cust_rep = {c[0]: R.choice(reps_by_region[c[6]]) for c in customers}
    oid, lid, retid = 1, 1, 1
    for d in daterange(START, END):
        growth = 1.0 + 0.12 * ((d - START).days / 365.0)
        weekday = 0.45 if d.weekday() >= 5 else 1.0
        spring = 0.35 if (d.month == 2 and d.day <= 10) else 1.0
        n = max(0, int(R.gauss(26, 5) * growth * weekday * spring))
        for _ in range(n):
            c = R.choice(customers)
            ctype = c[2]
            _, (qlo, qhi), pref = CUSTOMER_TYPES[ctype]
            recent = (END - d).days
            if recent <= 5 and R.random() < 0.35:
                status = "pending"
            else:
                status = R.choices(["completed", "cancelled"], weights=[95, 5])[0]
            rep = cust_rep[c[0]] if R.random() < 0.9 else R.choice(reps_by_region[c[6]])
            orders.append((oid, f"SO{d:%y%m%d}{oid:06d}", d, c[0], rep, status))
            k = R.choices([1, 2, 3, 4], weights=[35, 35, 20, 10])[0]
            weights = [pref[p[3]] * seasonal(p[3], d) for p in PRODUCTS]
            chosen = set()
            for _ in range(k):
                p = R.choices(PRODUCTS, weights=weights)[0]
                if p[0] in chosen:
                    continue
                chosen.add(p[0])
                qty = int(R.randint(qlo, qhi) * seasonal(p[3], d) ** 0.5)
                qty = max(1, qty)
                disc = R.uniform(0.82, 0.98) if ctype in ("医药商业", "连锁药店") else R.uniform(0.9, 1.0)
                price = money(p[6] * disc)
                amt = money(price * qty)
                lines.append((lid, oid, p[0], qty, price, amt, money(amt * Decimal("0.13")), money(Decimal(str(p[7])) * qty)))
                if status == "completed" and R.random() < 0.018:
                    rd = d + dt.timedelta(days=R.randint(7, 75))
                    if rd <= END:
                        rq = max(1, int(qty * R.uniform(0.1, 1.0)))
                        reason = R.choices(["近效期", "包装破损", "质量投诉", "滞销"], weights=[4, 3, 1, 3])[0]
                        returns.append((retid, lid, rd, rq, money(price * rq), reason))
                        retid += 1
                lid += 1
            oid += 1
    return orders, lines, returns


def build_targets(orders, lines, customers):
    cust_region = {c[0]: c[6] for c in customers}
    order_map = {o[0]: o for o in orders}
    actual = {}
    for l in lines:
        o = order_map[l[1]]
        if o[5] != "completed":
            continue
        key = (month_start(o[2]), cust_region[o[3]], PROD[l[2]][3])
        actual[key] = actual.get(key, Decimal(0)) + l[5]
    targets = []
    m = START
    while m <= TARGET_END:
        for rid, *_ in REGIONS:
            for cat_id, _ in CATEGORIES:
                base = actual.get((m, rid, cat_id))
                if base is None or m >= month_start(END):
                    ref = actual.get((add_months(m, -12), rid, cat_id), Decimal(100000))
                    base = ref * Decimal("1.12")
                t = (base * Decimal(str(R.uniform(0.92, 1.15))) / 10000).quantize(Decimal("1")) * 10000
                targets.append((m, rid, cat_id, money(t)))
        m = add_months(m, 1)
    return targets


# ---------------------------------------------------------------- MES / LIMS
LINES = [
    (1, "颗粒一线", "颗粒剂车间", "颗粒剂", [101, 103]),
    (2, "颗粒二线", "颗粒剂车间", "颗粒剂", [101, 201]),
    (3, "片剂一线", "片剂车间", "片剂", [102, 202]),
    (4, "片剂二线", "片剂车间", "片剂", [402, 202]),
    (5, "软膏一线", "外用制剂车间", "软膏剂", [301, 302]),
    (6, "胶囊一线", "胶囊车间", "胶囊剂", [401]),
]
QC_ITEMS = {
    "颗粒剂": [("性状", None, None), ("水分", 0, 6.0), ("含量测定", 90, 110), ("装量差异", -5, 5), ("微生物限度", 0, 1000)],
    "片剂": [("性状", None, None), ("含量测定", 90, 110), ("溶出度", 75, 100), ("重量差异", -5, 5), ("微生物限度", 0, 1000)],
    "软膏剂": [("性状", None, None), ("含量测定", 90, 110), ("装量差异", -5, 5), ("微生物限度", 0, 100)],
    "胶囊剂": [("性状", None, None), ("水分", 0, 9.0), ("含量测定", 90, 110), ("崩解时限", 0, 30), ("微生物限度", 0, 1000)],
}


def build_mes():
    as_of = dt.datetime.combine(END, dt.time(23, 59))
    batches, inspections, deviations = [], [], []
    insp_id, dev_seq = 1, 1
    for line_id, lname, ws, form, prods in LINES:
        t = dt.datetime.combine(START, dt.time(8, 0)) + dt.timedelta(hours=R.randint(0, 24))
        seq = {}
        while t < as_of:
            pid = R.choice(prods)
            dur = dt.timedelta(hours=R.randint(20, 44))
            end = t + dur
            ym = f"{t:%y%m}"
            seq[ym] = seq.get(ym, 0) + 1
            batch_no = f"B{ym}{line_id}{seq[ym]:03d}"
            planned = R.randint(40, 120) * 1000
            if end > as_of:
                batches.append((batch_no, pid, line_id, t, None, planned, None, "in_process"))
                break
            month_factor = 1.0 + (0.01 if t.month in (6, 7, 8) else 0.0)   # 夏季湿热, 质量风险略高
            rejected = R.random() < 0.025 * month_factor * (1.6 if line_id == 5 else 1.0)
            yield_rate = R.uniform(0.90, 0.96) if rejected else R.uniform(0.955, 0.995)
            output = int(planned * yield_rate)
            status = "rejected" if rejected else "released"
            batches.append((batch_no, pid, line_id, t, end, planned, output, status))

            items = QC_ITEMS[form]
            fail_idx = R.randrange(1, len(items)) if rejected else None
            for i, (item, lo, hi) in enumerate(items):
                fail = (i == fail_idx) or (not rejected and R.random() < 0.004)
                if lo is None:
                    val, is_pass = None, not fail
                else:
                    mid = (lo + hi) / 2
                    span = (hi - lo) / 2
                    val = round(mid + R.uniform(-0.8, 0.8) * span, 3) if not fail else round(hi + R.uniform(0.02, 0.2) * span, 3)
                    is_pass = not fail
                inspections.append((insp_id, batch_no, item, val, lo, hi, is_pass, end + dt.timedelta(hours=R.randint(4, 36))))
                insp_id += 1

            if rejected or R.random() < 0.08:
                level = R.choice(["主要", "重大"]) if rejected else R.choices(["轻微", "主要", "重大"], weights=[70, 25, 5])[0]
                opened = t + dt.timedelta(hours=R.randint(1, int(dur.total_seconds() // 3600)))
                closed = opened + dt.timedelta(days=R.randint(2, 40), hours=R.randint(0, 23))
                if closed > as_of:
                    closed = None
                cat = R.choices(["设备", "物料", "工艺", "人员", "环境"], weights=[3, 2, 3, 1, 1])[0]
                deviations.append((f"DEV{opened:%y%m}{dev_seq:04d}", batch_no, level, cat, opened, closed))
                dev_seq += 1
            t = end + dt.timedelta(hours=R.randint(2, 30))
    return batches, inspections, deviations


# ---------------------------------------------------------------- QMS 质量反馈
FEEDBACK_SYMPTOMS = ["包装破损", "颗粒结块", "片剂裂片", "软膏分层", "色泽异常", "装量不足", "标签错误", "异味"]


def build_qms(orders, lines, batches):
    """质量反馈: 约 1% 的已完成订单产生一条反馈, 通过 order_no / product_id / batch_no 关联 ERP 与 MES。"""
    products_by_order = {}
    for l in lines:
        products_by_order.setdefault(l[1], []).append(l[2])
    batches_by_product = {}
    for b in batches:
        batches_by_product.setdefault(b[1], []).append(b)
    feedback, seq = [], 1
    for o in orders:
        if o[5] != "completed" or R.random() > 0.01:
            continue
        prods = products_by_order.get(o[0], [])
        if not prods:
            continue
        pid = R.choice(prods)
        reported = min(END, o[2] + dt.timedelta(days=R.randint(7, 120)))
        produced = [b[0] for b in batches_by_product.get(pid, []) if b[3].date() <= reported]
        batch = R.choice(produced) if produced and R.random() < 0.85 else None
        severity = R.choices(["轻微", "一般", "严重"], weights=[70, 25, 5])[0]
        cost = R.uniform(200, 8000) * (1.5 if severity == "严重" else 1.0)
        feedback.append((f"FB{reported:%y%m}{seq:05d}", o[1], batch, pid, reported, severity,
                         R.choice(FEEDBACK_SYMPTOMS), R.randint(1, 80), money(cost)))
        seq += 1
    return feedback


# ---------------------------------------------------------------- 输出
def lit(v):
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, Decimal)):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, dt.datetime):
        return f"'{v:%Y-%m-%d %H:%M:%S}'"
    if isinstance(v, dt.date):
        return f"'{v:%Y-%m-%d}'"
    return "'" + str(v).replace("'", "''") + "'"


def write_inserts(f, table, cols, rows, chunk=500):
    for i in range(0, len(rows), chunk):
        part = rows[i:i + chunk]
        f.write(f"INSERT INTO {table} ({', '.join(cols)}) VALUES\n")
        f.write(",\n".join("(" + ", ".join(lit(v) for v in r) + ")" for r in part))
        f.write(";\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "out"))
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    regions, customers, reps = build_master()
    orders, lines, returns = build_sales(customers, reps)
    targets = build_targets(orders, lines, customers)
    batches, inspections, deviations = build_mes()
    feedback = build_qms(orders, lines, batches)

    with open(os.path.join(args.out, "erp_data.sql"), "w", encoding="utf-8") as f:
        f.write("-- generated by demo/generate.py, seed=%d\nBEGIN;\n" % SEED)
        write_inserts(f, "region", ["region_id", "region_name", "manager_name"], regions)
        write_inserts(f, "product_category", ["category_id", "category_name"], CATEGORIES)
        write_inserts(f, "product", ["product_id", "product_code", "product_name", "category_id", "spec", "is_otc", "list_price", "std_cost"],
                      [(p[0], p[1], p[2], p[3], p[4], p[5], money(p[6]), money(p[7])) for p in PRODUCTS])
        write_inserts(f, "customer", ["customer_id", "customer_name", "customer_type", "hospital_level", "province", "city", "region_id", "created_date"], customers)
        write_inserts(f, "sales_rep", ["rep_id", "rep_name", "region_id", "hire_date"], reps)
        write_inserts(f, "sales_order", ["order_id", "order_no", "order_date", "customer_id", "rep_id", "status"], orders)
        write_inserts(f, "sales_order_line", ["line_id", "order_id", "product_id", "qty", "unit_price", "amount_excl_tax", "tax_amount", "cost_amount"], lines)
        write_inserts(f, "return_order", ["return_id", "line_id", "return_date", "qty", "amount_excl_tax", "reason"], returns)
        write_inserts(f, "sales_target", ["target_month", "region_id", "category_id", "target_amount"], targets)
        f.write("COMMIT;\n")

    with open(os.path.join(args.out, "mes_data.sql"), "w", encoding="utf-8") as f:
        f.write("-- generated by demo/generate.py, seed=%d\nSTART TRANSACTION;\n" % SEED)
        write_inserts(f, "material", ["product_id", "product_name", "dosage_form"], [(p[0], p[2], p[8]) for p in PRODUCTS])
        write_inserts(f, "production_line", ["line_id", "line_name", "workshop", "dosage_form"], [l[:4] for l in LINES])
        write_inserts(f, "production_batch", ["batch_no", "product_id", "line_id", "start_time", "end_time", "planned_qty", "output_qty", "status"], batches)
        write_inserts(f, "qc_inspection", ["inspection_id", "batch_no", "test_item", "result_value", "spec_low", "spec_high", "is_pass", "inspected_at"], inspections)
        write_inserts(f, "deviation", ["deviation_id", "batch_no", "level", "category", "opened_at", "closed_at"], deviations)
        f.write("COMMIT;\n")

    with open(os.path.join(args.out, "qms_data.sql"), "w", encoding="utf-8") as f:
        f.write("-- generated by demo/generate.py, seed=%d\nBEGIN;\n" % SEED)
        write_inserts(f, "field_feedback",
                      ["feedback_id", "order_no", "batch_no", "product_id", "reported_at", "severity",
                       "symptom", "qty", "handling_cost"], feedback)
        f.write("COMMIT;\n")

    print(f"ERP: {len(customers)} customers, {len(reps)} reps, {len(orders)} orders, {len(lines)} lines, "
          f"{len(returns)} returns, {len(targets)} targets")
    print(f"MES: {len(batches)} batches, {len(inspections)} inspections, {len(deviations)} deviations")
    print(f"QMS: {len(feedback)} field feedback")


if __name__ == "__main__":
    main()
