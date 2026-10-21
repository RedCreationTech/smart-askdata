"""同义词管理端到端验收: 测试链接 → 从近邻一键加同义词 → 再测已命中 → CSV 导入 (预检报错) → 发布 → 问数直接命中
→ 问数反馈 (澄清中选择指标) 生成待审核建议 → 采纳 → 清理。

前置: Core (3000) + AI Plane (8100, 需要向量召回) + Demo 数据库已启动, 前端已编译。
运行: python3 tools/e2e_terms_flow.py [--base http://localhost:3000] [--shots /tmp/e2e-terms] [--headed]
"""
import argparse
import os
import re
import sys

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, os.path.dirname(__file__))
from e2e_metric_flow import api, publish_now  # noqa: E402

WORDS = ["营业额", "订单量", "药店客户"]
CSV = "说法,类型,目标\n进货额,同义词,不存在的指标\n药店客户,值别名,客户类型=连锁药店|单体药店\n"


def cleanup(base, why):
    call = api(base, "lisi")
    items = call("GET", "/semantic/terms?status=all")[1]["items"]
    gone = [t for t in items if t["text"] in WORDS]
    for t in gone:
        call("DELETE", f"/semantic/terms/{t['id']}")
    if gone:
        print(f"· {why}: 删除词条", "、".join(t["text"] for t in gone))
    if call("GET", "/semantic/changes")[1]["count"] > 0:
        status, r = call("POST", "/releases", {"notes": f"E2E 同义词流程{why}"})
        assert status == 201, r
        print(f"· {why}: 发布清理版本", r["version_label"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--shots", default="/tmp/e2e-terms")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    os.makedirs(args.shots, exist_ok=True)
    cleanup(args.base, "运行前清理")
    step = [0]

    def shot(page, name):
        step[0] += 1
        page.screenshot(path=f"{args.shots}/{step[0]:02d}-{name}.png", full_page=False)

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
    cleanup(args.base, "运行后清理")
    if errors:
        print("浏览器错误:", *errors, sep="\n  ")
        sys.exit(1)
    print("全部通过, 截图:", args.shots)


def flow(page, args, shot):
    menu = lambda name: page.get_by_role("menuitem", name=name).click()  # noqa: E731

    def ask(q):
        menu("智能问数")
        page.get_by_role("button", name="新对话").click()
        page.get_by_label("输入问题").fill(q)
        page.get_by_role("button", name="发送").click()
        return page.locator(".answer-card").last

    page.goto(args.base + "/")
    page.get_by_label("用户名").fill("lisi")
    page.get_by_label("密码").fill("demo123")
    page.get_by_role("button", name="登录").click()

    # ---------------------------------------------------------------- 测试链接: 没识别的说法
    menu("同义词")
    link = page.locator(".link-card")
    page.get_by_label("测试问句").fill("今年的营业额")
    link.get_by_role("button", name="测试").click()
    expect(link.locator(".lk-unknown").first).to_have_text(re.compile("营业额"), timeout=20000)
    expect(link).to_contain_text("会先让用户确认")
    shot(page, "link-unknown")
    print("✓ 测试链接: “营业额” 未识别, 规则会先让用户确认, 并给出相近的指标")

    # 从近邻一键添加同义词, 保存后自动重测
    link.locator(".residual button", has_text="销售收入").first.click()
    dialog = page.get_by_role("dialog", name="新建词条")
    expect(dialog.get_by_label("说法")).to_have_value("营业额")
    dialog.get_by_role("button", name="保存").click()
    expect(page.get_by_text(re.compile("已添加"))).to_be_visible(timeout=10000)
    expect(link.locator(".lk-metric", has_text="营业额")).to_be_visible(timeout=20000)
    expect(link).to_contain_text("直接查询: 销售收入")
    shot(page, "link-fixed")
    print("✓ 一键添加 “营业额 → 销售收入”, 工作区里再测已命中")

    # ---------------------------------------------------------------- CSV 导入
    page.get_by_role("button", name="导入").click()
    imp = page.get_by_role("dialog", name="导入词条 (CSV)")
    imp.get_by_label("CSV 内容").fill(CSV)
    imp.get_by_role("button", name="预检").click()
    expect(imp).to_contain_text("共 2 行, 可导入 1 行, 1 行有问题", timeout=10000)
    expect(imp.locator(".ant-table")).to_contain_text("找不到目标对象")
    shot(page, "import-dry-run")
    imp.get_by_role("button", name="导入 1 条").click()
    expect(page.get_by_text(re.compile("已导入 1 条"))).to_be_visible(timeout=10000)
    page.get_by_label("搜索词条").fill("药店客户")
    row = page.locator("tr.ant-table-row", has_text="药店客户")
    expect(row).to_contain_text("客户类型：连锁药店、单体药店")
    expect(row).to_contain_text("导入")
    page.get_by_label("搜索词条").fill("")
    print("✓ CSV 导入: 预检逐行报错, 只导入合法的 1 行")

    # ---------------------------------------------------------------- 发布 → 问数直接命中
    page.locator(".changes-banner").get_by_role("button", name="查看并发布").click()
    pub = page.get_by_role("dialog", name="发布语义模型")
    expect(pub.get_by_text("校验通过")).to_be_visible(timeout=60000)
    expect(pub.locator(".change-list")).to_contain_text("营业额")
    pub.get_by_label("发布说明").fill("新增同义词 (E2E)")
    publish_now(pub)
    expect(page.get_by_text(re.compile("已发布并激活"))).to_be_visible(timeout=60000)
    card = ask("今年的营业额")
    expect(card.locator(".tag.metric")).to_contain_text("销售收入", timeout=90000)
    expect(card.locator("button.option")).to_have_count(0)
    shot(page, "ask-direct")
    print("✓ 发布后 “今年的营业额” 直接按销售收入出数, 不再澄清")

    # ---------------------------------------------------------------- 问数反馈 → 同义词建议
    card = ask("今年订单量")
    option = card.locator("button.option").filter(has=page.locator(".option-label").get_by_text("订单数", exact=True))
    expect(option).to_be_visible(timeout=90000)
    option.click()
    expect(page.locator(".answer-card").last.locator(".tag.metric")).to_contain_text("订单数", timeout=90000)
    print("✓ “今年订单量” 先澄清, 用户选 “订单数” 后出数")
    menu("同义词")
    hint = page.locator(".ant-alert", has_text="来自问数反馈的同义词建议待审核")
    expect(hint).to_be_visible(timeout=10000)
    hint.get_by_role("button", name="去审核").click()
    row = page.locator("tr.ant-table-row", has_text="订单量")
    expect(row).to_contain_text("问数反馈")
    expect(row).to_contain_text("订单数")
    shot(page, "feedback-suggestion")
    row.get_by_role("button", name="采纳").click()
    expect(page.get_by_text(re.compile("已采纳 1 条"))).to_be_visible(timeout=10000)
    print("✓ 问数反馈生成 “订单量 → 订单数” 待审核建议, 建模师采纳 (发布后生效)")


if __name__ == "__main__":
    main()
