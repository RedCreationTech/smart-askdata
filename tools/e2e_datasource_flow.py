"""数据源接入端到端验收: 新建数据源 (测试连接 → 保存并扫描) → 浏览表结构与样例 → 选表生成语义草稿
→ 数据集与关系页调整 → 从度量候选定义指标 → 发布 → 问数生效 → 清理 (废弃、发布、删除数据源)。

前置: Core (3000) + AI Plane (8100) + Demo 数据库已启动, 前端已编译 (npx shadow-cljs compile app)。
运行: . /tmp/ai.env && python3 tools/e2e_datasource_flow.py [--base http://localhost:3000] [--shots /tmp/e2e-ds] [--headed]

连接信息默认取环境变量 ASKDATA_DATASOURCES 里 erp 的配置 (与 AI Plane 相同), 也可用 --pg-* 参数指定。
脚本登记数据源 e2e_erp (指向 Demo ERP 库), 结束时清理; 已废弃的草稿对象会留在工作区, 下次运行生成的 ref 自动加后缀。
"""
import argparse
import json
import os
import re
import sys
import time

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, os.path.dirname(__file__))
from e2e_metric_flow import api, publish_now  # noqa: E402

CODE = "e2e_erp"
NAME = "E2E ERP 库"
TABLES = ["sales_order", "sales_order_line", "customer"]
METRIC_LABEL = "接入测试金额"
DATASET_LABEL = "接入测试订单"
DIM_LABEL = "接入订单状态"


def e2e_objects(call):
    """工作区里属于 e2e_erp 的对象 (未废弃): 数据集、维度、关系, 以及基于这些数据集的指标。"""
    st = call("GET", "/semantic/structure")[1]
    live = lambda xs: [x for x in xs if x["status"] != "deprecated"]  # noqa: E731
    ds = {d["ref"] for d in live(st["datasets"]) if d["definition"].get("datasource") == CODE}
    dims = [d for d in live(st["dimensions"]) if d["definition"]["dataset"] in ds]
    rels = [r for r in live(st["relationships"]) if {r["definition"]["from"], r["definition"]["to"]} & ds]
    metrics = []
    for m in call("GET", "/semantic/objects?kind=metric")[1]["items"]:
        if m["status"] != "deprecated" and m["ref"].startswith("metric.e2e_"):
            metrics.append(m)
    return ds, dims, rels, metrics, st


def cleanup(base, why):
    """废弃 e2e_erp 相关对象 → 发布 → 删除数据源。开始前与结束后各执行一次, 保证可重复运行。"""
    call = api(base, "admin")
    ds, dims, rels, metrics, st = e2e_objects(call)
    by_ref = {x["ref"]: x for k in ("datasets", "dimensions", "relationships") for x in st[k]}
    for m in metrics:
        obj = call("GET", f"/semantic/objects/{m['ref']}")[1]["object"]
        call("POST", f"/semantic/objects/{m['ref']}/deprecate", {"revision": obj["revision"]})
    for ref in [r["ref"] for r in rels] + [d["ref"] for d in dims] + sorted(ds):
        call("POST", f"/semantic/objects/{ref}/deprecate", {"revision": by_ref[ref]["revision"]})
    if metrics or ds:
        print(f"· {why}: 废弃 {len(metrics)} 个指标、{len(ds)} 个数据集、{len(dims)} 个维度、{len(rels)} 条关系")
    if call("GET", "/semantic/changes")[1]["count"] > 0:
        status, r = call("POST", "/releases", {"notes": f"E2E 数据源流程{why}"})
        assert status == 201, r
        print(f"· {why}: 发布清理版本", r["version_label"])
    for d in call("GET", "/datasources")[1]["items"]:
        if d["code"] == CODE:
            status, r = call("DELETE", f"/datasources/{d['id']}")
            assert status == 200, r
            print(f"· {why}: 删除数据源", CODE)


def main():
    erp = json.loads(os.environ.get("ASKDATA_DATASOURCES", "{}")).get("erp", {})
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--shots", default="/tmp/e2e-ds")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--pg-host", default=erp.get("host", "localhost"))
    ap.add_argument("--pg-port", default=str(erp.get("port", 5432)))
    ap.add_argument("--pg-db", default=erp.get("database", "demo_erp"))
    ap.add_argument("--pg-user", default=erp.get("user", "postgres"))
    ap.add_argument("--pg-password", default=erp.get("password", ""))
    ap.add_argument("--keep", action="store_true", help="结束时不清理 (便于手工查看)")
    args = ap.parse_args()
    os.makedirs(args.shots, exist_ok=True)
    cleanup(args.base, "运行前清理")
    metric_ref = "metric.e2e_amount_" + time.strftime("%m%d%H%M%S")
    step = [0]

    def shot(page, name):
        step[0] += 1
        page.screenshot(path=f"{args.shots}/{step[0]:02d}-{name}.png", full_page=False)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        page = browser.new_page(viewport={"width": 1440, "height": 960}, locale="zh-CN")
        console_errors = []
        page.on("console", lambda m: m.type == "error" and not m.text.startswith("Failed to load resource")
                and console_errors.append(m.text))
        page.on("pageerror", lambda e: console_errors.append(str(e)))

        def menu(name):
            page.get_by_role("menuitem", name=name).click()

        def choose(control, option, search=False):
            control.click()
            if search:
                page.keyboard.type(option)
            dropdown = page.locator(".ant-select-dropdown:not(.ant-select-dropdown-hidden)").last
            dropdown.locator(".ant-select-item-option", has_text=option).first.click()

        def login(user):
            page.get_by_label("用户名").fill(user)
            page.get_by_label("密码").fill("demo123")
            page.get_by_role("button", name="登录").click()

        def logout():
            page.get_by_role("button", name="用户菜单").click()
            page.get_by_role("menuitem", name="退出登录").click()

        try:
            flow(page, args, metric_ref, shot, menu, choose, login, logout)
        except Exception:
            page.screenshot(path=f"{args.shots}/failed.png", full_page=False)
            print("失败截图:", f"{args.shots}/failed.png")
            raise
        browser.close()

    if not args.keep:
        cleanup(args.base, "运行后清理")
    if console_errors:
        print("浏览器错误:", *console_errors, sep="\n  ")
        sys.exit(1)
    print("全部通过, 截图:", args.shots)


def flow(page, args, metric_ref, shot, menu, choose, login, logout):
    if True:
        # ---------------------------------------------------------------- 权限: 建模师能浏览, 不能登记
        page.goto(args.base + "/")
        login("lisi")
        menu("数据源")
        expect(page.get_by_text("demo_erp").first).to_be_visible()
        expect(page.get_by_role("button", name="新建数据源")).to_have_count(0)
        print("✓ 建模师 (lisi) 可以浏览数据源, 没有“新建数据源”入口")
        logout()

        # ---------------------------------------------------------------- 新建向导
        login("admin")
        menu("数据源")
        page.get_by_role("button", name="新建数据源").click()
        wiz = page.get_by_role("dialog", name="新建数据源")
        wiz.get_by_role("button", name="下一步").click()
        expect(wiz.get_by_text("请填写名称")).to_be_visible()
        wiz.get_by_label("名称").fill(NAME)
        wiz.get_by_label("编码").fill("E2E-erp")
        wiz.get_by_label("主机").fill(args.pg_host)
        wiz.get_by_label("端口").fill(args.pg_port)
        wiz.get_by_label("数据库").fill(args.pg_db)
        wiz.get_by_label("用户名").fill(args.pg_user)
        wiz.get_by_label("密码").fill("wrong-password")
        wiz.get_by_role("button", name="下一步").click()
        expect(wiz.get_by_text("小写字母开头")).to_be_visible()
        wiz.get_by_label("编码").fill(CODE)
        wiz.get_by_role("button", name="下一步").click()
        wiz.get_by_role("button", name="测试连接").click()
        expect(page.locator(".ant-notification-notice").get_by_text("连接失败")).to_be_visible(timeout=20000)
        expect(wiz.get_by_role("button", name="下一步")).to_be_disabled()
        shot(page, "wizard-test-failed")
        wiz.get_by_role("button", name="上一步").click()
        wiz.get_by_label("密码").fill(args.pg_password)
        wiz.get_by_role("button", name="下一步").click()
        wiz.get_by_role("button", name="测试连接").click()
        expect(page.locator(".ant-notification-notice").get_by_text(re.compile("连接成功"))).to_be_visible(timeout=20000)
        shot(page, "wizard-test-ok")
        wiz.get_by_role("button", name="下一步").click()
        expect(wiz.locator(".ant-descriptions")).to_contain_text(CODE)
        wiz.get_by_role("button", name="保存并扫描").click()
        expect(wiz.get_by_text(f"已接入 {NAME}")).to_be_visible(timeout=60000)
        expect(wiz.get_by_text(re.compile(r"扫描到 \d+ 张表"))).to_be_visible()
        shot(page, "wizard-scanned")
        print("✓ 新建向导: 编码校验、错误密码被拒、测试连接通过、保存并扫描")
        wiz.get_by_role("button", name="查看表结构").click()

        # ---------------------------------------------------------------- 详情: 表结构与样例
        expect(page.locator(".page-head")).to_contain_text(NAME)
        expect(page.locator(".page-head")).to_contain_text("可用")
        tables = page.locator(".ds-tables")
        page.get_by_label("搜索表").fill("sales_order_line")
        tables.locator("tr.ant-table-row", has_text="sales_order_line").click()
        card = page.locator(".ant-card", has=page.get_by_role("tab", name=re.compile("^字段")))
        expect(card).to_contain_text("public.sales_order_line")
        expect(card.locator("tr.ant-table-row", has_text="order_id")).to_contain_text("sales_order.order_id")
        page.get_by_role("tab", name="样例数据").click()
        expect(card.locator(".sample-sql")).to_contain_text('LIMIT 20', timeout=20000)
        expect(card.locator(".ant-table-tbody tr.ant-table-row").filter(visible=True)).to_have_count(20)
        shot(page, "table-sample")
        print("✓ 详情: 字段含外键 order_id → sales_order.order_id; 样例数据 20 行 (只读、带 LIMIT)")
        page.get_by_role("tab", name=re.compile("^字段")).click()

        # 勾选三张表 (搜索间保留选择) → 生成语义草稿
        for t in TABLES:
            page.get_by_label("搜索表").fill(t)
            page.get_by_label(f"选择 {t}", exact=True).check()
        page.get_by_label("搜索表").fill("")
        expect(page.get_by_role("button", name="生成语义草稿 (3)")).to_be_enabled()
        shot(page, "tables-checked")
        page.get_by_role("button", name="生成语义草稿 (3)").click()
        result = page.get_by_role("dialog", name="语义草稿已生成")
        expect(result.get_by_text(re.compile(r"新建 \d+ 个草稿对象"))).to_be_visible(timeout=20000)
        expect(result).to_contain_text("3 个数据集")
        expect(result).to_contain_text("关系")
        page.wait_for_timeout(500)
        shot(page, "bootstrap-result")
        call = api(args.base, "admin")
        ds_refs, dims, rels, _, st = e2e_objects(call)
        assert len(ds_refs) == 3 and len(rels) == 2, (ds_refs, rels)
        order_ds = next(d for d in st["datasets"] if d["ref"] in ds_refs and d["definition"]["source"]["table"] == "sales_order")
        line_ds = next(d for d in st["datasets"] if d["ref"] in ds_refs and d["definition"]["source"]["table"] == "sales_order_line")
        status_dim = next(d for d in dims if d["definition"]["dataset"] == order_ds["ref"] and d["definition"]["expr"] == "status")
        date_dim = next(d for d in dims if d["definition"]["dataset"] == order_ds["ref"] and d["definition"]["expr"] == "order_date")
        assert status_dim["definition"].get("value_index"), status_dim
        print(f"✓ 生成草稿: 3 个数据集, {len(dims)} 个维度, 2 条关系 ({', '.join(r['ref'] for r in rels)})")
        # ---------------------------------------------------------------- 从度量候选定义指标
        result.locator("button.measure-btn", has_text="amount_excl_tax").click()
        expect(page.locator(".page-head")).to_contain_text("新建 · 未保存")
        expect(page.get_by_label("度量表达式")).to_have_value("amount_excl_tax")
        expect(page.locator(".ant-form-item", has=page.get_by_label("数据集"))).to_contain_text(line_ds["ref"])
        page.get_by_label("ref").fill(metric_ref)
        page.get_by_label("名称").fill(METRIC_LABEL)
        choose(page.get_by_label("时间维度"), date_dim["ref"], search=True)
        page.get_by_label("单位").fill("元")
        page.get_by_role("button", name="运行").click()
        expect(page.locator(".preview-card .ant-table-tbody > tr.ant-table-row").first).to_be_visible(timeout=30000)
        page.get_by_role("button", name="保存草稿").click()
        expect(page.get_by_text(re.compile("已保存到工作区"))).to_be_visible(timeout=10000)
        shot(page, "metric-saved")
        print(f"✓ 指标: 从度量候选 amount_excl_tax 预填, 定义 {METRIC_LABEL} ({metric_ref}), 试算经关系按下单日期过滤")

        # ---------------------------------------------------------------- 数据集与关系页
        menu("数据集与关系")
        expect(page.locator(".changes-banner")).to_contain_text("未发布变更")
        page.get_by_label("搜索数据集").fill(CODE)
        expect(page.locator("tr.ant-table-row")).to_have_count(3)
        page.locator("tr.ant-table-row").filter(has=page.get_by_text(order_ds["ref"], exact=True)).click()
        drawer = page.get_by_role("dialog").filter(has_text=order_ds["ref"])
        expect(drawer).to_be_visible()
        expect(drawer.locator(".rel-item:not(.muted)")).to_have_count(2)
        drawer.get_by_label("名称", exact=True).fill(DATASET_LABEL)
        drawer.locator(".ant-card", has_text="基本信息").get_by_role("button", name="保存").click()
        expect(page.get_by_text("数据集已保存 (草稿)")).to_be_visible(timeout=10000)
        name_input = drawer.get_by_label(f"维度名称 {status_dim['ref']}")
        name_input.fill(DIM_LABEL)
        drawer.locator("tr.ant-table-row", has=page.get_by_label(f"维度名称 {status_dim['ref']}")) \
            .get_by_role("button", name="保存").click()
        expect(page.get_by_text("维度已保存 (草稿)")).to_be_visible(timeout=10000)
        shot(page, "dataset-drawer")
        print(f"✓ 数据集与关系: 数据集改名为 {DATASET_LABEL}, 维度改名为 {DIM_LABEL}, 关系 2 条")
        page.keyboard.press("Escape")

        # 已建模的表再次生成: 不重复创建
        menu("数据源")
        page.get_by_role("link", name=NAME).click()
        page.get_by_label("搜索表").fill("sales_order_line")
        expect(page.locator(".ds-tables tr.ant-table-row", has_text="sales_order_line")).to_contain_text("已建模")
        page.get_by_label("选择 sales_order_line", exact=True).check()
        page.get_by_role("button", name="生成语义草稿 (1)").click()
        result = page.get_by_role("dialog", name="语义草稿已生成")
        expect(result.get_by_text("没有新建对象")).to_be_visible(timeout=20000)
        expect(result).to_contain_text("已建模, 跳过")
        result.locator(".ant-modal-footer").get_by_role("button", name="关闭").click()
        print("✓ 已建模的表显示“已建模”, 再次生成不重复创建")

        # ---------------------------------------------------------------- 发布并问数
        menu("数据集与关系")
        page.locator(".changes-banner").get_by_role("button", name="查看并发布").click()
        dialog = page.get_by_role("dialog", name="发布语义模型")
        expect(dialog.get_by_text("校验通过")).to_be_visible(timeout=60000)
        expect(dialog.locator(".change-list")).to_contain_text(DATASET_LABEL)
        dialog.get_by_label("发布说明").fill("接入 e2e_erp 并新增指标 (E2E)")
        publish_now(dialog)
        expect(page.get_by_text(re.compile("已发布并激活"))).to_be_visible(timeout=60000)
        print("✓ 发布: 校验通过, 新版本已激活")

        menu("智能问数")
        page.get_by_role("button", name="新对话").click()
        page.get_by_label("输入问题").fill(f"今年{METRIC_LABEL}按{DIM_LABEL}")
        page.get_by_role("button", name="发送").click()
        answer = page.locator(".answer-card").last
        expect(answer.locator(".tag.metric")).to_contain_text(METRIC_LABEL, timeout=90000)
        expect(answer).to_contain_text(DIM_LABEL, timeout=90000)
        expect(answer.locator(".ant-table, .chart").first).to_be_visible(timeout=60000)
        shot(page, "ask-new-source")
        print(f"✓ 问数: “今年{METRIC_LABEL}按{DIM_LABEL}” 走新数据源出数")


if __name__ == "__main__":
    main()
