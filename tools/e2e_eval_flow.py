"""评测端到端验收: 导入 Demo 验收集 → 按标签运行 (进度 → 全部通过) → 导入一个故意写错期望的用例 → 运行 → 失败项
展开看到计划差异 → “重跑失败的用例” 预填 → 发布前评测 (有失败用例: 暂不激活 → 版本列表里是 “候选” 并显示评测结果
→ 从列表激活) → 清理 (删除测试用例与测试词条, 发布清理版本)。

前置: Core (3000) + AI Plane (8100) + Demo 数据库已启动, 前端已编译。
运行: python3 tools/e2e_eval_flow.py [--base http://localhost:3000] [--shots /tmp/e2e-eval] [--headed]
"""
import argparse
import os
import re
import sys

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, os.path.dirname(__file__))
from e2e_metric_flow import api  # noqa: E402

BAD_CASE = """as_of: "2026-09-23"
cases:
  - code: E2E01
    title: 故意写错的期望 (E2E)
    question: 上个月销售收入是多少?
    tags: [e2e]
    expect:
      intent: metric_query
      plan: {metrics: [metric.sales_qty]}
"""


TERM = "E2E评测词"


def cleanup(base):
    call = api(base, "lisi")
    for c in call("GET", "/eval/cases")[1]["items"]:
        if c["code"].startswith("E2E"):
            call("DELETE", f"/eval/cases/{c['id']}")
    for t in call("GET", "/semantic/terms?status=all")[1]["items"]:
        if t["text"] == TERM:
            call("DELETE", f"/semantic/terms/{t['id']}")
    if call("GET", "/semantic/changes")[1]["count"] > 0:
        status, r = call("POST", "/releases", {"notes": "E2E 评测流程清理"})
        assert status == 201, r
        print("· 发布清理版本", r["version_label"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--shots", default="/tmp/e2e-eval")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    os.makedirs(args.shots, exist_ok=True)
    cleanup(args.base)
    step = [0]

    def shot(page, name):
        step[0] += 1
        page.screenshot(path=f"{args.shots}/{step[0]:02d}-{name}.png")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        page = browser.new_page(viewport={"width": 1440, "height": 960}, locale="zh-CN")
        errors = []
        page.on("console", lambda m: m.type == "error" and not m.text.startswith("Failed to load resource") and errors.append(m.text))
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            flow(page, args, shot)
        except Exception:
            page.screenshot(path=f"{args.shots}/failed.png")
            print("失败截图:", f"{args.shots}/failed.png")
            raise
        browser.close()
    cleanup(args.base)
    if errors:
        print("浏览器错误:", *errors, sep="\n  ")
        sys.exit(1)
    print("全部通过, 截图:", args.shots)


def flow(page, args, shot):
    page.goto(args.base + "/")
    page.get_by_label("用户名").fill("lisi")
    page.get_by_label("密码").fill("demo123")
    page.get_by_role("button", name="登录").click()
    page.get_by_role("menuitem", name="评测").click()

    # ---------------------------------------------------------------- 用例: 导入 Demo 验收集
    page.get_by_role("tab", name="用例").click()
    page.get_by_role("button", name="导入 Demo 验收集").click()
    expect(page.get_by_text(re.compile(r"已导入 25 个用例"))).to_be_visible(timeout=10000)
    cases = page.locator("tr.ant-table-row").filter(visible=True)
    expect(cases.filter(has_text="Q01")).to_have_count(1)
    print("✓ 导入 Demo 验收集 25 个用例")

    # ---------------------------------------------------------------- 按标签运行
    page.get_by_role("button", name="运行评测").click()
    start = page.get_by_role("dialog", name="运行评测")
    start.get_by_text("按标签", exact=True).click()
    start.get_by_label("标签", exact=True).click()
    page.keyboard.type("basic")
    page.locator(".ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option", has_text="basic").first.click()
    page.keyboard.press("Escape")
    start.get_by_label("说明").fill("E2E 按标签")
    start.get_by_role("button", name=re.compile(r"运行 3 个用例")).click()
    run = page.locator(".eval-run")
    expect(run).to_contain_text("E2E 按标签", timeout=10000)
    expect(run).to_contain_text("全部通过", timeout=120000)
    expect(run.locator(".ant-statistic")).to_contain_text("3 / 3")
    shot(page, "run-passed")
    print("✓ 按标签 basic 运行 3 个用例: 进度 → 全部通过")

    # ---------------------------------------------------------------- 故意写错期望的用例
    page.get_by_role("tab", name="用例").click()
    page.get_by_role("button", name="导入 YAML").click()
    imp = page.get_by_role("dialog", name="导入用例 (YAML)")
    imp.get_by_label("YAML 内容").fill(BAD_CASE)
    imp.get_by_role("button", name="导入").click()
    expect(page.get_by_text(re.compile(r"已导入 1 个用例 \(新增 1"))).to_be_visible(timeout=10000)
    page.get_by_role("button", name="运行评测").click()
    start = page.get_by_role("dialog", name="运行评测")
    start.get_by_text("指定用例", exact=True).click()
    start.get_by_label("用例", exact=True).click()
    for code in ["E2E01", "Q01"]:
        page.keyboard.type(code)
        page.locator(".ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option", has_text=code).first.click()
    page.keyboard.press("Escape")
    start.get_by_role("button", name=re.compile(r"运行 2 个用例")).click()
    expect(run).to_contain_text("有失败", timeout=120000)
    expect(run.locator(".ant-statistic")).to_contain_text("1 / 2")
    expect(run.locator(".eval-breakdown")).to_contain_text("计划 失败 1")
    bad = run.locator("tr.ant-table-row", has_text="E2E01")
    expect(bad).to_contain_text("未通过")
    bad.locator(".ant-table-row-expand-icon").click()
    detail = run.locator(".eval-detail")
    expect(detail).to_contain_text("metrics: 期望 ['metric.sales_qty']")
    expect(detail).to_contain_text("metric.sales_revenue")
    expect(detail.locator("pre.sql")).to_contain_text("SELECT")
    detail.get_by_role("button", name="查看问答追溯").click()
    trace = page.get_by_role("dialog", name="问答追溯")
    expect(trace).to_contain_text("上个月销售收入是多少")
    trace.get_by_role("tab", name="SQL").click()
    expect(trace.locator("pre.sql")).to_contain_text("SELECT")
    trace.get_by_role("tab", name="口径").click()
    expect(trace).to_contain_text("销售收入")
    page.locator(".ant-drawer-close").click()
    expect(trace).to_have_count(0)
    shot(page, "run-failed-detail")
    print("✓ 写错期望的用例被判为未通过, 展开看到计划差异、实际计划与 SQL, 可打开问答追溯")

    run.get_by_role("button", name="重跑失败的用例").click()
    start = page.get_by_role("dialog", name="运行评测")
    expect(start.get_by_role("button", name=re.compile(r"运行 1 个用例"))).to_be_visible()
    start.get_by_role("button", name="取消").click()
    print("✓ “重跑失败的用例” 预填了失败的 1 个用例")

    # ---------------------------------------------------------------- 发布前评测: 有失败用例 → 暂不激活 → 从版本列表激活
    status, _ = api(args.base, "lisi")("POST", "/semantic/terms", {"text": TERM, "kind": "synonym", "target": "metric.sales_revenue"})
    assert status in (200, 201), status
    page.get_by_role("menuitem", name="版本与发布").click()
    page.get_by_role("button", name="新建发布").click()
    pub = page.get_by_role("dialog", name="发布语义模型")
    expect(pub.get_by_text("校验通过")).to_be_visible(timeout=60000)
    expect(pub.locator(".change-list")).to_contain_text(TERM)
    pub.get_by_label("发布说明").fill("E2E 发布前评测")
    pub.get_by_role("button", name=re.compile(r"下一步: 评测 \d+ 个用例")).click()
    expect(pub.locator(".pre-eval-stats")).to_be_visible(timeout=600000)
    expect(pub).to_contain_text("1 个用例未通过")
    expect(pub.locator(".pre-eval-fails")).to_contain_text("E2E01")
    expect(pub.get_by_role("button", name="仍然激活")).to_be_visible()
    label = re.search(r"候选版本 (\S+) 已生成", pub.locator(".pre-eval").inner_text()).group(1)
    shot(page, "publish-eval-failed")
    pub.get_by_role("button", name="暂不激活").click()
    expect(page.get_by_text(re.compile(f"候选版本 {label} 已保存"))).to_be_visible()
    row = page.locator("tr.ant-table-row", has_text=label)
    expect(row).to_contain_text("候选")
    expect(row.locator(".ant-tag-error")).to_contain_text(re.compile(r"通过 \d+/\d+"))
    expect(page.locator(".changes-banner")).to_be_visible()          # 问数仍用旧版本, 工作区的变更还没生效
    row.get_by_role("button", name="激活").click()
    page.locator(".ant-popconfirm").get_by_role("button", name="确认切换").click()
    expect(page.get_by_text(f"已切换到 {label}")).to_be_visible()
    expect(row).to_contain_text("当前生效")
    expect(page.locator(".changes-banner")).to_have_count(0)
    shot(page, "candidate-activated")
    print(f"✓ 发布前评测有 1 个未通过: 暂不激活, 候选版本 {label} 在版本列表里显示评测结果, 从列表激活后生效")


if __name__ == "__main__":
    main()
