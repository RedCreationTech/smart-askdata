"""指标管理端到端验收: 新建指标 → 试算 → 保存 → 同义词 → 发布 → 问数生效 → 知识图谱 → 向量召回澄清 → 回滚 → 恢复。

前置: Core (3000) + AI Plane (8100) + Demo 数据库已启动, 前端已编译 (npx shadow-cljs compile app)。
运行: python3 tools/e2e_metric_flow.py [--base http://localhost:3000] [--shots /tmp/e2e] [--headed]

脚本会在工作区新建 metric.sales_revenue_incl_tax (含税销售收入) 并发布一个新版本; 已存在时先废弃再重建。
"""
import argparse
import json
import os
import re
import sys
import urllib.request
from http.cookiejar import CookieJar

from playwright.sync_api import expect, sync_playwright

REF = "metric.sales_revenue_incl_tax"
LABEL = "含税销售收入"
SYNONYM = "含税收入"


def publish_now(dialog):
    """不经评测直接发布: 关掉 “发布前评测” 开关 (没有验收用例时开关不出现)。"""
    sw = dialog.get_by_role("switch", name="发布前评测")
    if sw.count() and sw.is_checked():
        sw.click()
    dialog.get_by_role("button", name="发布并生效").click()


def api(base, user):
    """带会话的最小 JSON 客户端, 用于准备/清理数据 (不经过界面)。"""
    jar = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def call(method, path, body=None):
        req = urllib.request.Request(base + "/api/v1" + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with opener.open(req) as r:
                t = r.read().decode()
                return r.status, (json.loads(t) if t else None)
        except urllib.error.HTTPError as e:
            t = e.read().decode()
            return e.code, (json.loads(t) if t else None)

    call("POST", "/auth/login", {"username": user, "password": "demo123"})
    return call


def prepare(base):
    """保证起点干净: 上次运行留下的指标先废弃; 若它在当前生效版本里, 先发布一个清理版本,
    这样后面的“回滚”能回到一个确实不含该指标的版本。"""
    call = api(base, "lisi")
    status, obj = call("GET", f"/semantic/objects/{REF}")
    if status == 200 and obj["object"]["status"] != "deprecated":
        call("POST", f"/semantic/objects/{REF}/deprecate", {"revision": obj["object"]["revision"]})
        print("· 已废弃上次运行留下的", REF)
    if call("GET", "/semantic/changes")[1]["count"] > 0:
        status, r = call("POST", "/releases", {"notes": "E2E 运行前清理"})
        assert status == 201, r
        print("· 发布清理版本", r["version_label"])
    status, obj = call("GET", f"/semantic/objects/{REF}")
    # 已废弃的 ref 不能重建, 由界面打开后保存即恢复为草稿
    return "exists" if status == 200 else "new"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--shots", default="/tmp/e2e-metrics")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    os.makedirs(args.shots, exist_ok=True)
    state = prepare(args.base)
    before = api(args.base, "lisi")("GET", "/releases")[1]["items"]
    active_before = next(r for r in before if r["active"])
    step = [0]

    def shot(page, name):
        step[0] += 1
        page.screenshot(path=f"{args.shots}/{step[0]:02d}-{name}.png", full_page=False)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        page = browser.new_page(viewport={"width": 1440, "height": 960}, locale="zh-CN")
        console_errors = []
        # 预期内的 4xx/5xx (未登录的 /me、故意写错的试算) 浏览器也会记一条 "Failed to load resource", 这里只收集脚本异常
        page.on("console", lambda m: m.type == "error" and not m.text.startswith("Failed to load resource")
                and console_errors.append(m.text))
        page.on("pageerror", lambda e: console_errors.append(str(e)))

        def menu(name):
            page.get_by_role("menuitem", name=name).click()

        def choose(control, option, search=False):
            """antd Select: 点开下拉 (可搜索的先输入文字过滤, 下拉是虚拟列表), 在当前可见的下拉框里点选项。"""
            control.click()
            if search:
                page.keyboard.type(option)
            dropdown = page.locator(".ant-select-dropdown:not(.ant-select-dropdown-hidden)").last
            dropdown.locator(".ant-select-item-option", has_text=option).first.click()

        def login(user):
            page.get_by_label("用户名").fill(user)
            page.get_by_label("密码").fill("demo123")
            page.get_by_role("button", name="登录").click()

        def release_row(label):
            return page.locator("tr.ant-table-row").filter(has=page.get_by_text(label, exact=True))

        # ---------------------------------------------------------------- 权限: 业务用户看不到指标管理
        page.goto(args.base + "/")
        login("zhangwei")
        expect(page.get_by_text("今天想了解什么?")).to_be_visible()
        expect(page.get_by_role("menuitem", name="指标")).to_have_count(0)
        page.goto(args.base + "/#/model/metrics")
        expect(page.get_by_text("没有访问该页面的权限")).to_be_visible()
        print("✓ 业务用户 (zhangwei) 无指标管理入口, 直接访问被拦截")
        page.get_by_role("button", name="用户菜单").click()
        page.get_by_role("menuitem", name="退出登录").click()

        # ---------------------------------------------------------------- 建模师登录
        login("lisi")
        menu("指标")
        expect(page.get_by_role("button", name="新建指标")).to_be_visible()
        expect(page.locator("a.metric-link").first).to_be_visible()
        shot(page, "metric-list")
        page.get_by_label("搜索指标").fill("销售收入")

        # 打开已有指标, 修改后离开 → 提示未保存
        page.locator("a.metric-link", has_text=re.compile("^销售收入$")).click()
        expect(page.get_by_role("heading", name="销售收入")).to_be_visible()
        expect(page.get_by_text("metric.sales_revenue · revision")).to_be_visible()
        expect(page.locator(".syn", has_text="营收")).to_be_visible()
        page.get_by_label("负责人").fill("财务部 (临时)")
        menu("指标")
        leave = page.get_by_role("dialog", name="放弃未保存的修改?")
        expect(leave).to_be_visible()
        shot(page, "leave-confirm")
        leave.get_by_role("button", name="继续编辑").click()
        page.get_by_role("button", name="放弃修改", exact=True).click()
        expect(page.locator(".page-head").get_by_text("已发布", exact=True)).to_be_visible()
        print("✓ 打开已有指标, 未保存修改离开时提示")

        # 搜索: 同义词可搜到
        page.get_by_role("button", name="返回指标列表").click()
        page.get_by_label("搜索指标").fill("营收")
        expect(page.locator("a.metric-link")).to_have_count(1)
        page.get_by_label("搜索指标").fill("")

        # ---------------------------------------------------------------- 新建指标
        if state == "new":
            page.get_by_role("button", name="新建指标").click()
            expect(page.get_by_role("heading", name="新建指标")).to_be_visible()
            page.get_by_label("ref").fill(REF)
        else:
            # 上次运行留下的已废弃对象: 直接打开编辑, 保存即恢复为草稿
            page.goto(args.base + f"/#/model/metrics/{REF}")
            expect(page.get_by_text(REF + " · revision")).to_be_visible()
        page.get_by_label("名称").fill(LABEL)
        page.get_by_label("负责人").fill("财务部")
        page.get_by_role("radio", name="原子指标").check()
        choose(page.get_by_label("数据集"), "ds.sales_line", search=True)
        choose(page.get_by_label("聚合"), "sum")
        choose(page.get_by_label("时间维度"), "dim.order_date")
        page.get_by_label("度量表达式").fill("amount_incl_tax")  # 故意写错的列名
        if page.locator(".filter-row").count() == 0:
            page.get_by_role("button", name="添加条件").click()
        row = page.locator(".filter-row").first
        choose(row.get_by_label("过滤维度"), "dim.order_status", search=True)
        choose(row.get_by_label("运算符"), "属于")
        if row.locator(".ant-select-selection-item", has_text="已完成").count() == 0:
            choose(row.get_by_label("取值"), "已完成")
            page.keyboard.press("Escape")
        page.get_by_label("单位").fill("元")
        page.get_by_label("自动换算为万元 / 亿元").check()
        page.get_by_label(re.compile("^口径说明")).fill("已完成订单的含税销售金额 (不含税金额 + 增值税); 不扣减退货; 按下单日期统计。")

        # 试算: 列名写错 → 数据源报错
        page.get_by_role("button", name="运行").click()
        expect(page.get_by_text("试算失败")).to_be_visible(timeout=20000)
        expect(page.locator(".preview-card")).to_contain_text("amount_incl_tax")
        shot(page, "preview-error")
        print("✓ 试算: 错误列名被数据源拒绝并提示")
        page.get_by_label("度量表达式").fill("amount_excl_tax + tax_amount")
        page.get_by_role("button", name="运行").click()
        rows = page.locator(".preview-card .ant-table-tbody > tr.ant-table-row")
        expect(rows).to_have_count(9, timeout=20000)
        expect(page.locator(".sql-collapse")).to_contain_text("postgres")
        choose(page.get_by_label("分组维度"), "dim.region", search=True)
        choose(page.get_by_label("时间粒度"), "不分时间")
        page.get_by_role("button", name="运行").click()
        expect(rows.first).to_contain_text("大区", timeout=20000)
        shot(page, "preview-by-region")
        print("✓ 试算: 今年按月 9 行; 按大区分组")

        page.get_by_role("button", name=re.compile("^(保存草稿|恢复为草稿)$")).click()
        expect(page.get_by_text(re.compile("已保存到工作区"))).to_be_visible(timeout=10000)
        expect(page.locator(".page-head").get_by_text("草稿 · 未发布")).to_be_visible()
        expect(page.locator(".changes-banner")).to_contain_text("未发布变更")
        syn = page.get_by_label(f"为 {LABEL} 添加同义词")
        syn.fill(SYNONYM)
        syn.press("Enter")
        expect(page.locator(".syn", has_text=SYNONYM)).to_be_visible()
        shot(page, "saved-draft")
        print("✓ 保存到工作区, 添加同义词", SYNONYM)

        # ---------------------------------------------------------------- 发布
        page.locator(".changes-banner").get_by_role("button", name="查看并发布").click()
        dialog = page.get_by_role("dialog", name="发布语义模型")
        expect(dialog.get_by_text("校验通过")).to_be_visible(timeout=30000)
        expect(dialog.locator(".change-list")).to_contain_text(LABEL)
        expect(dialog.locator(".change-list")).to_contain_text(SYNONYM)
        dialog.get_by_label("发布说明").fill("新增含税销售收入 (E2E)")
        shot(page, "publish-dialog")
        # 发布前评测 (有验收用例时默认打开): 候选版本 → 评测 → 激活
        next_btn = dialog.get_by_role("button", name=re.compile(r"下一步: 评测 \d+ 个用例"))
        expect(next_btn).to_be_visible()
        next_btn.click()
        expect(dialog.get_by_text(re.compile(r"候选版本 .+ 已生成"))).to_be_visible(timeout=60000)
        expect(dialog.locator(".pre-eval-stats")).to_be_visible(timeout=600000)
        expect(dialog.get_by_text("全部通过, 可以激活")).to_be_visible()
        shot(page, "publish-eval-passed")
        label = re.search(r"候选版本 (\S+) 已生成", dialog.locator(".pre-eval").inner_text()).group(1)
        dialog.get_by_role("button", name=f"激活 {label}").click()
        expect(page.get_by_text(re.compile(f"已激活 {label}"))).to_be_visible(timeout=30000)
        expect(page.locator(".changes-banner")).to_have_count(0)
        menu("版本与发布")
        row = page.locator("tr.ant-table-row", has_text=label)
        expect(row).to_contain_text("当前生效")
        expect(row).to_contain_text(re.compile(r"通过 (\d+)/\1"))
        row.get_by_role("button", name=f"对比 {label}").click()
        drawer = page.get_by_role("dialog", name=f"版本对比 · {label}")
        items = drawer.locator(".diff-list")
        expect(items).to_contain_text(LABEL)
        expect(items).to_contain_text(SYNONYM)
        expect(items.locator(".ant-tag", has_text="新增")).to_have_count(2)
        drawer.get_by_label("对比基准").click()
        page.locator(".ant-select-item-option", has_text="工作区").first.click()
        expect(drawer).to_contain_text("两边的语义模型完全一致")
        shot(page, "release-diff")
        page.locator(".ant-drawer-close").click()
        expect(drawer).to_have_count(0)
        print(f"✓ 发布: 校验通过 → 候选版本 {label} 评测全部通过 → 激活, 版本列表显示评测结果; 对比上一版本看到新增的指标与同义词")

        # ---------------------------------------------------------------- 问数生效
        menu("智能问数")
        page.get_by_role("button", name="新对话").click()
        page.get_by_label("输入问题").fill("上个月各大区含税收入")
        page.get_by_role("button", name="发送").click()
        card = page.locator(".answer-card").last
        expect(card.locator(".tag.metric")).to_contain_text(LABEL, timeout=60000)
        expect(card.locator(".ant-table, .chart").first).to_be_visible(timeout=60000)
        shot(page, "ask-new-metric")
        print("✓ 问数: “含税收入” 通过新同义词命中", LABEL)

        # ---------------------------------------------------------------- 知识图谱
        menu("知识图谱")
        expect(page.locator(".graph-health")).to_contain_text("个指标")
        choose(page.get_by_label("聚焦对象"), f"指标 · {LABEL}", search=True)
        detail = page.locator(".graph-detail")
        expect(detail).to_contain_text("计算自")
        expect(detail).to_contain_text("销售订单明细")
        expect(detail).to_contain_text(SYNONYM)
        expect(page.locator(".graph-canvas canvas").first).to_be_visible()
        shot(page, "knowledge-graph")
        print("✓ 知识图谱: 新指标的数据集、同义词与可分析维度都已连上")

        # ---------------------------------------------------------------- 向量召回: 词典里没有的说法
        menu("智能问数")
        page.get_by_role("button", name="新对话").click()
        page.get_by_label("输入问题").fill("今年的营业额")
        page.get_by_role("button", name="发送").click()
        option = page.locator(".answer-card").last.locator("button.option").filter(
            has=page.locator(".option-label").get_by_text("销售收入", exact=True))
        expect(option).to_be_visible(timeout=60000)
        shot(page, "vector-clarify")
        option.click()
        expect(page.locator(".answer-card").last.locator(".tag.metric")).to_contain_text("销售收入", timeout=60000)
        print("✓ 向量召回: “营业额” 给出候选 “销售收入”, 选择后直接出数")

        # ---------------------------------------------------------------- 回滚
        menu("版本与发布")
        row = release_row(active_before["version_label"])
        row.get_by_role("button", name=re.compile("(回滚|切换)到此版本")).click()
        page.get_by_role("button", name="确认切换").click()
        expect(row.get_by_text("当前生效")).to_be_visible(timeout=10000)
        expect(page.locator(".changes-banner")).to_contain_text("未发布变更")
        shot(page, "rolled-back")
        menu("智能问数")
        page.get_by_role("button", name="新对话").click()
        page.get_by_label("输入问题").fill("上个月各大区含税收入")
        page.get_by_role("button", name="发送").click()
        page.wait_for_function("() => { const c=[...document.querySelectorAll('.answer-card')].pop();"
                               " return c && !c.querySelector('.ant-steps'); }", timeout=60000)
        card = page.locator(".answer-card").last
        assert LABEL not in card.inner_text(), "回滚后不应再使用新指标"
        print("✓ 回滚到", active_before["version_label"], "后问数不再使用新指标:", card.inner_text().split("\n")[0][:60])

        # 恢复: 重新切回新版本
        menu("版本与发布")
        newest = page.locator("tr.ant-table-row").first
        newest.get_by_role("button", name=re.compile("切换到此版本")).click()
        page.get_by_role("button", name="确认切换").click()
        expect(newest.get_by_text("当前生效")).to_be_visible(timeout=10000)
        print("✓ 已切回最新版本")

        browser.close()
        if console_errors:
            print("浏览器控制台错误:", *console_errors, sep="\n  ")
            sys.exit(1)
    print("全部通过, 截图在", args.shots)


if __name__ == "__main__":
    main()
