"""管理页端到端验收 (06 §3.9): 用户与角色 → 数据权限 (模拟 / 行级策略开关 / 指标授权) → 审计日志 → 问数运营。

1. 新建 (或编辑) 用户 e2e_sales: 业务分析师, 属性 regions = 华南大区
2. 模拟 “上个月各大区销售收入”: 审批通过并注入 大区 ∈ 华南大区
3. 停用行级策略 → 再模拟: 不注入任何过滤 → 重新启用
4. 给业务分析师加 “禁止 销售数量” → 模拟 “上个月销售数量”: 拒绝执行 → 删除该授权;
   加列级策略 “业务分析师 · 客户 · 脱敏” → 模拟与以该用户身份真实问数都显示脱敏的客户名称
5. 审计日志按 user.* / policy.* 过滤, 能看到刚才的操作
6. 问数运营: 合并相同问题; 把一条问题加为验收用例; “补同义词” 跳到同义词页并测试该问题的链接

前置: Core (3000) + AI Plane (8100) + Demo 数据库已启动, 前端已编译。
运行: python3 tools/e2e_admin_flow.py [--base http://localhost:3000] [--shots /tmp/e2e-admin] [--headed]
"""
import argparse
import os
import re
import sys

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, os.path.dirname(__file__))
from e2e_metric_flow import api  # noqa: E402

USER = "e2e_sales"
PASSWORD = "e2e-pass-123"
NAME = "E2E 华南销售"
POLICY = "销售按大区隔离"


def dropdown_option(page, text):
    return page.locator(".ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option", has_text=text).first


def prepare(base):
    """起点: e2e_sales 若已存在则清空属性; 上次失败残留的 “禁止 销售数量” 授权删掉; 行级策略保持启用。"""
    call = api(base, "admin")
    users = call("GET", "/admin/users")[1]["items"]
    me = next((u for u in users if u["username"] == USER), None)
    if me:
        call("PUT", f"/admin/users/{me['id']}", {"display_name": NAME, "roles": ["analyst"], "attributes": {}, "status": "active",
                                                  "password": PASSWORD})
    restore(base)
    return me is not None


def restore(base):
    call = api(base, "admin")
    pol = call("GET", "/admin/policies")[1]
    for g in pol["metric_grants"]:
        if g["selector"] == "metric.sales_qty":
            call("DELETE", f"/admin/grants/metric/{g['id']}")
    for c in pol.get("column_policies", []):
        if c["dim_ref"] == "dim.customer_name":
            call("DELETE", f"/admin/policies/column/{c['id']}")
    for p in pol["row_policies"]:
        if p["name"] == POLICY and not p["enabled"]:
            call("PUT", f"/admin/policies/row/{p['id']}",
                 {**{k: p[k] for k in ("name", "role_id", "dim_ref", "op", "value_expr", "exempt_role_ids")},
                  "datasources": p["scope"].get("datasources", []), "enabled": True})
    for c in api(base, "lisi")("GET", "/eval/cases")[1]["items"]:
        if c["code"].startswith("E2E"):
            api(base, "lisi")("DELETE", f"/eval/cases/{c['id']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--shots", default="/tmp/e2e-admin")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    os.makedirs(args.shots, exist_ok=True)
    existed = prepare(args.base)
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
            flow(page, args.base, existed, shot)
        except Exception:
            page.screenshot(path=f"{args.shots}/failed.png")
            print("失败截图:", f"{args.shots}/failed.png")
            raise
        finally:
            restore(args.base)
        browser.close()
    if errors:
        print("浏览器错误:", *errors, sep="\n  ")
        sys.exit(1)
    print("全部通过, 截图:", args.shots)


def simulate(page, question):
    card = page.locator(".sim-card")
    card.get_by_label("模拟问题").fill(question)
    card.get_by_role("button", name="模拟").click()
    result = card.locator(".sim-result")
    expect(result.locator(".ant-alert")).to_be_visible(timeout=60000)
    return result


def flow(page, base, existed, shot):
    page.goto(base + "/")
    page.get_by_label("用户名").fill("admin")
    page.get_by_label("密码").fill("demo123")
    page.get_by_role("button", name="登录").click()

    # ---------------------------------------------------------------- 1. 用户
    page.get_by_role("menuitem", name="用户与角色").click()
    if existed:
        page.get_by_role("button", name=f"编辑 {USER}").click()
        dlg = page.get_by_role("dialog", name=f"编辑用户 {USER}")
    else:
        page.get_by_role("button", name="新建用户").click()
        dlg = page.get_by_role("dialog", name="新建用户")
        dlg.get_by_label("用户名").fill(USER)
        dlg.get_by_label("姓名").fill(NAME)
        dlg.get_by_label("初始密码").fill(PASSWORD)
        dlg.get_by_label("角色").click()
        dropdown_option(page, "只读用户").click()      # 默认的只读用户去掉
        dropdown_option(page, "业务分析师").click()
        page.keyboard.press("Escape")
    dlg.get_by_role("button", name="添加属性").click()
    dlg.get_by_label("属性名").last.fill("regions")
    dlg.get_by_label("属性值 regions").click()
    page.keyboard.type("华南大区")
    page.keyboard.press("Enter")
    page.keyboard.press("Escape")
    shot(page, "user-modal")
    dlg.get_by_role("button", name="保存").click()
    expect(page.get_by_text("已创建用户" if not existed else "已保存用户")).to_be_visible()
    row = page.locator("tr.ant-table-row", has_text=USER)
    expect(row).to_contain_text("业务分析师")
    expect(row).to_contain_text("regions: 华南大区")
    print("✓ 用户", "编辑" if existed else "新建", f"{USER}: 业务分析师, regions = 华南大区")

    # ---------------------------------------------------------------- 2. 模拟: 注入行级过滤
    page.get_by_role("menuitem", name="数据权限").click()
    card = page.locator(".sim-card")
    card.get_by_label("模拟用户").click()
    dropdown_option(page, NAME).click()
    result = simulate(page, "上个月各大区销售收入")
    expect(result).to_contain_text("审批通过")
    expect(result).to_contain_text("华南大区")
    expect(result).to_contain_text("regions: 华南大区")
    shot(page, "simulate-approved")
    print("✓ 模拟: 审批通过, 注入 大区 ∈ 华南大区")

    # ---------------------------------------------------------------- 3. 停用行级策略 → 不注入
    page.get_by_role("switch", name=f"启用 {POLICY}").click()
    expect(page.get_by_text("已保存行级策略, 立即生效")).to_be_visible()
    expect(page.get_by_role("switch", name=f"启用 {POLICY}")).not_to_be_checked()
    result = simulate(page, "上个月各大区销售收入")
    expect(result).to_contain_text("不注入任何过滤")
    page.get_by_role("switch", name=f"启用 {POLICY}").click()
    expect(page.get_by_role("switch", name=f"启用 {POLICY}")).to_be_checked()
    print("✓ 停用行级策略后模拟不再注入过滤, 已重新启用")

    # ---------------------------------------------------------------- 4. 指标授权: 禁止 → 拒绝执行
    page.get_by_label("授权角色").click()
    dropdown_option(page, "业务分析师").click()
    page.get_by_label("授权范围").click()
    page.keyboard.type("metric.sales_qty")
    dropdown_option(page, "metric.sales_qty").click()
    page.keyboard.press("Escape")
    page.get_by_label("授权效果").click()
    dropdown_option(page, "禁止").click()
    page.locator(".grant-card").get_by_role("button", name="添加", exact=True).click()
    expect(page.get_by_text("已添加指标授权")).to_be_visible()
    grant = page.locator("tr.ant-table-row", has_text="metric.sales_qty")
    expect(grant).to_contain_text("禁止")
    result = simulate(page, "上个月销售数量是多少")
    expect(result).to_contain_text("拒绝执行")
    expect(result).to_contain_text("销售数量")
    shot(page, "simulate-denied")
    grant.get_by_role("button", name="删除授权").click()
    page.locator(".ant-popconfirm").get_by_role("button", name="删除").click()
    expect(page.get_by_text("已删除指标授权")).to_be_visible()
    expect(page.locator("tr.ant-table-row", has_text="metric.sales_qty")).to_have_count(0)
    print("✓ 禁止业务分析师看 销售数量 → 模拟被拒绝, 删除授权后恢复")

    # ---------------------------------------------------------------- 4b. 列级策略: 业务分析师看客户名称脱敏
    page.get_by_label("列级策略角色").click()
    dropdown_option(page, "业务分析师").click()
    page.get_by_label("列级策略维度").click()
    page.keyboard.type("customer_name")
    dropdown_option(page, "dim.customer_name").click()
    page.get_by_label("列级策略模式").click()
    dropdown_option(page, "脱敏").click()
    page.locator(".col-card").get_by_role("button", name="添加").click()
    expect(page.get_by_text("已保存列级策略, 立即生效")).to_be_visible()
    expect(page.locator(".col-card tr.ant-table-row", has_text="dim.customer_name")).to_contain_text("业务分析师")
    result = simulate(page, "上季度退货率最高的5个客户")
    expect(result).to_contain_text("审批通过")
    expect(result).to_contain_text("已脱敏")
    shot(page, "column-mask-simulate")

    # 以这个用户身份真的问一次: 客户名称脱敏显示
    other = page.context.browser.new_page(viewport={"width": 1440, "height": 960}, locale="zh-CN")
    other.goto(base + "/")
    other.get_by_label("用户名").fill(USER)
    other.get_by_label("密码").fill(PASSWORD)
    other.get_by_role("button", name="登录").click()
    other.get_by_label("输入问题").fill("上季度退货率最高的5个客户")
    other.get_by_role("button", name="发送").click()
    card = other.locator(".answer-card").last
    expect(card).to_contain_text("已脱敏", timeout=90000)
    view = card.get_by_label("展示方式")
    if view.count():
        view.get_by_text("表格", exact=True).click()
    cells = card.locator(".ant-table-tbody tr.ant-table-row td:first-child")
    expect(cells.first).to_contain_text("*", timeout=30000)
    assert all("*" in t for t in cells.all_inner_texts()), cells.all_inner_texts()
    shot(other, "column-mask-answer")
    other.close()
    print("✓ 列级策略: 业务分析师的客户名称脱敏, 模拟与以该用户身份真实问数都显示脱敏后的客户名称")

    # ---------------------------------------------------------------- 5. 审计
    page.get_by_role("menuitem", name="审计日志").click()
    page.get_by_label("动作").click()
    page.keyboard.type("policy.")
    dropdown_option(page, "policy.*").click()
    rows = page.locator("tr.ant-table-row")
    # 动作列显示中文名称 (原始动作编码在提示里)
    expect(rows.first).to_contain_text(re.compile("策略|授权"), timeout=10000)
    expect(rows.filter(has_text="删除指标授权").first).to_be_visible()
    expect(rows.filter(has_text="保存行级策略").first).to_be_visible()
    expect(rows.filter(has_text="保存列级策略").first).to_be_visible()
    expect(rows.filter(has_text="登录")).to_have_count(0)
    page.get_by_label("动作").click()
    page.keyboard.type("user.")
    dropdown_option(page, "user.*").click()
    expect(rows.first).to_contain_text("修改用户", timeout=10000)
    expect(rows.first).to_contain_text("华南大区")
    rows.first.locator(".ant-table-row-expand-icon").click()
    expect(page.locator("pre.sql").first).to_contain_text("regions")
    shot(page, "audit")
    page.get_by_text("时间线", exact=True).click()
    tl = page.locator(".audit-timeline")
    expect(tl).to_contain_text("修改用户")
    expect(tl.locator(".tl-date").first).to_have_text(re.compile(r"\d{4}-\d{2}-\d{2}"))
    page.get_by_text("表格", exact=True).click()
    print("✓ 审计日志按 policy.* / user.* 过滤, 看到刚才的授权、策略与用户变更; 时间线视图按天分组")

    # ---------------------------------------------------------------- 6. 问数运营
    page.get_by_role("menuitem", name="问数运营").click()
    rows = page.locator(".content-runs tr.ant-table-row")
    expect(rows.first).to_be_visible(timeout=10000)
    merged = page.locator(".times-tag")
    n_merged = merged.count()
    page.get_by_role("switch", name="合并相同问题").click()
    expect(merged).to_have_count(0)          # 不合并: 每次问答一行
    page.get_by_role("switch", name="合并相同问题").click()
    expect(merged).to_have_count(n_merged)
    first = rows.first
    question = first.locator("b").first.inner_text()
    # 点问题打开问答追溯
    first.locator("a.run-q").click()
    trace = page.get_by_role("dialog", name="问答追溯")
    expect(trace).to_contain_text(question)
    trace.get_by_role("tab", name=re.compile("审计")).click()
    expect(trace).to_contain_text("提问")
    expect(trace).to_contain_text("查看问答追溯")
    shot(page, "run-trace")
    page.locator(".ant-drawer-close").click()
    expect(trace).to_have_count(0)
    first.get_by_role("button", name="加为验收用例").click()
    dlg = page.get_by_role("dialog", name="加为验收用例")
    dlg.get_by_label("用例编号").fill("E2E-OPS1")
    dlg.get_by_role("button", name="添加").click()
    expect(page.get_by_text("已加为验收用例 E2E-OPS1")).to_be_visible()
    shot(page, "ops")
    print(f"✓ 问数运营: 合并相同问题 ({n_merged} 组重复), 点问题打开追溯 (含审计), 把 “{question}” 加为验收用例 E2E-OPS1")

    rows.first.get_by_role("button", name="补同义词").click()
    expect(page).to_have_url(re.compile(r"#/model/terms"))
    link = page.locator(".link-card")
    expect(link.get_by_label("测试问句")).to_have_value(question)
    expect(link.locator(".link-sentence")).to_be_visible(timeout=30000)
    shot(page, "terms-link")
    print("✓ “补同义词” 跳到同义词页并测试了这句问题的链接")


if __name__ == "__main__":
    main()
