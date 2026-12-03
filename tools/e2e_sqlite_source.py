"""1-D2 端到端验收: SQLite (第 6 种数据源) 在真实浏览器里走通 新建向导 → 测试连接 → 保存并扫描 → 表结构与样例。

前置: tools/local/up.sh 已启动 Core 与 AI Plane; demo/generate_sources.py 已生成 SQLite 靶库。
运行: python3 tools/e2e_sqlite_source.py [--base http://localhost:3100] [--shots /tmp/e2e-sqlite] [--headed]

结束时删除登记的数据源, 可重复运行。核心证据: 表单字段按类型自动增减 (主机/端口/用户名/密码 都不填),
连接测试与扫描全程不需要改 Core 的问数链路。
"""
import argparse
import os
import re
import sys

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, os.path.dirname(__file__))
from e2e_metric_flow import api  # noqa: E402

CODE = "e2e_sqlite"
NAME = "E2E 车间人员库"
TABLES = {"staff", "shift_schedule", "training_course", "training_record"}
DEFAULT_DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "tools", "local", ".run", "zz-sqlite.db")


def delete_source(base):
    call = api(base, "admin")
    for d in call("GET", "/datasources")[1]["items"]:
        if d["code"] == CODE:
            status, r = call("DELETE", f"/datasources/{d['id']}")
            assert status == 200, r
            print("· 删除数据源", CODE)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3100")
    ap.add_argument("--shots", default="/tmp/e2e-sqlite")
    ap.add_argument("--db", default=os.environ.get("ZZ_SQLITE_FILE") or DEFAULT_DB)
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--keep", action="store_true", help="结束时不清理 (便于手工查看)")
    args = ap.parse_args()
    if not os.path.isfile(args.db):
        sys.exit(f"SQLite 靶库不存在: {args.db} (先运行 demo/generate_sources.py)")
    os.makedirs(args.shots, exist_ok=True)
    delete_source(args.base)                      # 上次留下的同名数据源会挡住编码校验
    step = [0]

    def shot(page, name):
        step[0] += 1
        page.screenshot(path=f"{args.shots}/{step[0]:02d}-{name}.png")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        page = browser.new_page(viewport={"width": 1440, "height": 960}, locale="zh-CN")
        errors = []
        page.on("console", lambda m: m.type == "error" and not m.text.startswith("Failed to load resource")
                and errors.append(m.text))
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            flow(page, args, shot)
        except Exception:
            page.screenshot(path=f"{args.shots}/failed.png")
            print("失败截图:", f"{args.shots}/failed.png")
            raise
        browser.close()

    if not args.keep:
        delete_source(args.base)
    if errors:
        print("浏览器错误:", *errors, sep="\n  ")
        sys.exit(1)
    print("全部通过, 截图:", args.shots)


def flow(page, args, shot):
    page.goto(args.base + "/")
    page.get_by_label("用户名").fill("admin")
    page.get_by_label("密码").fill("demo123")
    page.get_by_role("button", name="登录").click()
    page.get_by_role("menuitem", name="数据源").click()

    page.get_by_role("button", name="新建数据源").click()
    wiz = page.get_by_role("dialog", name="新建数据源")

    # ---------------------------------------------------------------- 表单字段按类型增减
    for label in ["主机", "端口", "数据库", "用户名", "密码"]:
        expect(wiz.get_by_label(label, exact=True)).to_be_visible()
    wiz.locator("label.ant-radio-button-wrapper", has_text="Neo4j 图数据库").click()
    # Neo4j 没有库名概念但字段保留 (可选), 连接四项照旧 —— 原有行为不变
    expect(wiz.get_by_label("主机", exact=True)).to_be_visible()
    expect(wiz.get_by_label("密码", exact=True)).to_be_visible()
    shot(page, "type-neo4j")

    wiz.locator("label.ant-radio-button-wrapper", has_text="SQLite 单文件库").click()
    for label in ["主机", "端口", "用户名", "密码"]:
        expect(wiz.get_by_label(label, exact=True)).to_have_count(0)
    expect(wiz.get_by_label("数据库", exact=True)).to_have_count(0)   # 已改名为 “数据库文件”
    expect(wiz.get_by_label("数据库文件")).to_be_visible()
    expect(wiz.get_by_text("AI Plane 以只读方式打开这个文件")).to_be_visible()
    shot(page, "type-sqlite")
    print("✓ 向导字段按类型自动增减: SQLite 只填文件路径, 不需要主机/端口/用户名/密码")

    wiz.get_by_label("名称").fill(NAME)
    wiz.get_by_label("编码").fill(CODE)
    wiz.get_by_label("数据库文件").fill(args.db)
    wiz.get_by_role("button", name="下一步").click()

    # ---------------------------------------------------------------- 测试连接
    expect(wiz.get_by_role("button", name="下一步")).to_be_disabled()
    wiz.get_by_role("button", name="测试连接").click()
    expect(page.locator(".ant-notification-notice").get_by_text(re.compile("连接成功"))).to_be_visible(timeout=30000)
    expect(page.locator(".ant-notification-notice").get_by_text(re.compile("版本: SQLite 3\\."))).to_be_visible()
    expect(page.locator(".ant-notification-notice").get_by_text(args.db, exact=False)).to_be_visible()
    shot(page, "test-ok")
    print("✓ 测试连接: 只读打开单文件库, 返回版本号与表数量")
    wiz.get_by_role("button", name="下一步").click()

    # ---------------------------------------------------------------- 保存并扫描
    expect(wiz.locator(".ant-descriptions")).to_contain_text(CODE)
    expect(wiz.locator(".ant-descriptions")).to_contain_text(args.db)
    expect(wiz.get_by_text("用户名", exact=True)).to_have_count(0)
    shot(page, "summary")
    wiz.get_by_role("button", name="保存并扫描").click()
    expect(wiz.get_by_text(f"已接入 {NAME}")).to_be_visible(timeout=90000)
    expect(wiz.get_by_text(re.compile(r"扫描到 4 张表、\d+ 个字段"))).to_be_visible()
    shot(page, "scanned")
    print("✓ 保存并扫描: 4 张表全部采集到字段、主键与画像")

    # ---------------------------------------------------------------- 详情: 表结构与样例
    wiz.get_by_role("button", name="查看表结构").click()
    expect(page.locator(".page-head")).to_contain_text(NAME)
    expect(page.locator(".page-head")).to_contain_text("可用")
    tables = page.locator(".ds-tables")
    expect(tables.locator("tr.ant-table-row").filter(visible=True)).to_have_count(len(TABLES))
    page.get_by_label("搜索表").fill("training_record")
    expect(tables.locator("tr.ant-table-row").filter(visible=True)).to_have_count(1)
    card = page.locator(".ant-card", has=page.get_by_role("tab", name=re.compile("^字段")))
    tables.locator("tr.ant-table-row", has_text="training_record").click()
    expect(card).to_contain_text("main.training_record", timeout=20000)
    expect(card.locator("tr.ant-table-row", has_text="staff_no")).to_contain_text("staff.staff_no", timeout=20000)
    print("✓ 字段视图: staff_no 显示推断出的关系 → staff.staff_no (与另外五种库同一套命名规则)")
    page.get_by_role("tab", name="样例数据").click()
    expect(card.locator(".sample-sql")).to_contain_text('SELECT * FROM "training_record" LIMIT 20', timeout=30000)
    expect(card.locator(".ant-table-tbody tr.ant-table-row").filter(visible=True).first).to_be_visible()
    shot(page, "sample")
    print("✓ 样例数据: 预览 SQL 走 sqlite 方言, 单表只读加 LIMIT")

    page.get_by_role("menuitem", name="数据源").click()
    expect(page.locator("tr.ant-table-row", has_text=NAME).first).to_contain_text("SQLite 单文件库")
    expect(page.locator("tr.ant-table-row", has_text=NAME).first).to_contain_text(args.db)
    shot(page, "list")
    print("✓ 列表: 类型标签 “SQLite 单文件库”, 地址栏显示文件路径而不是 host:port")


if __name__ == "__main__":
    main()
