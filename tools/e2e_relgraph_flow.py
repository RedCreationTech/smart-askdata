"""数据集关系图端到端验收 (06 §3.3):

1. 数据集与关系 → 关系图: 节点与关系都画出来, 没有结构问题, 发布校验通过
2. 单击 “生产批次” → 详情里列出引用与被引用; 点关系 → 关系详情 (关联字段、基数)
3. 打开 “连线”, 从 “销售代表” 拖到 “销售大区” → 抽屉里预填 关联数据集 = 销售大区, 本表字段按命名猜为 region_id
   → 添加 → 图上多一条关系
4. 再从 “质量偏差” (MES) 拖到 “客户” (ERP) → 添加 → 检查面板报 “跨数据源” 错误, 边标红
5. 在检查面板点这条错误 → 关系详情 → 删除; 再删掉第 3 步加的关系 → 回到起点
6. 双击节点打开数据集抽屉

前置: Core (3000) + AI Plane (8100) + Demo 数据库已启动, 前端已编译。
运行: python3 tools/e2e_relgraph_flow.py [--base http://localhost:3000] [--shots /tmp/e2e-relgraph] [--headed]
"""
import argparse
import os
import re
import sys

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, os.path.dirname(__file__))
from e2e_metric_flow import api  # noqa: E402

NEW_RELS = ["rel.sales_rep__region", "rel.deviation__customer"]


def cleanup(base):
    """把本测试加的关系废弃掉 (它们从未发布, 废弃后工作区与生效版本一致)。"""
    call = api(base, "lisi")
    for ref in NEW_RELS:
        status, obj = call("GET", f"/semantic/objects/{ref}")
        if status == 200 and obj["object"]["status"] != "deprecated":
            call("POST", f"/semantic/objects/{ref}/deprecate", {"revision": obj["object"]["revision"]})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--shots", default="/tmp/e2e-relgraph")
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
            flow(page, args.base, shot)
        except Exception:
            page.screenshot(path=f"{args.shots}/failed.png")
            print("失败截图:", f"{args.shots}/failed.png")
            raise
        finally:
            cleanup(args.base)
        browser.close()
    if errors:
        print("浏览器错误:", *errors, sep="\n  ")
        sys.exit(1)
    print("全部通过, 截图:", args.shots)


def node_xy(page, ref):
    """节点中心在页面上的坐标 (画布坐标 → 浏览器坐标)。"""
    return page.evaluate("""(id) => {
        const g = document.querySelector('.rel-canvas').__graph;
        const [x, y] = g.getClientByCanvas(g.getElementPosition(id));
        return [x, y];
    }""", ref)


def wait_graph(page, n_edges=None):
    page.wait_for_function("() => { const el = document.querySelector('.rel-canvas'); return el && el.__graph && el.__graph.rendered; }")
    if n_edges is not None:
        page.wait_for_function("(n) => document.querySelector('.rel-canvas').__graph.getEdgeData().length === n", arg=n_edges)
    page.wait_for_timeout(300)


def edge_count(page):
    return page.evaluate("() => document.querySelector('.rel-canvas').__graph.getEdgeData().length")


def drag(page, src, dst):
    x1, y1 = node_xy(page, src)
    x2, y2 = node_xy(page, dst)
    page.mouse.move(x1, y1)
    page.mouse.down()
    for i in range(1, 11):
        page.mouse.move(x1 + (x2 - x1) * i / 10, y1 + (y2 - y1) * i / 10)
    page.mouse.up()


def flow(page, base, shot):
    page.goto(base + "/")
    page.get_by_label("用户名").fill("lisi")
    page.get_by_label("密码").fill("demo123")
    page.get_by_role("button", name="登录").click()
    page.get_by_role("menuitem", name="数据集与关系").click()
    page.get_by_text("关系图", exact=True).click()
    wait_graph(page)
    check = page.locator(".rel-check")
    expect(check).to_contain_text("没有发现结构问题")
    n0 = edge_count(page)
    assert n0 >= 13, n0
    check.get_by_role("button", name="发布校验").click()
    expect(check).to_contain_text("发布校验通过", timeout=60000)
    shot(page, "graph")
    print(f"✓ 关系图: {n0} 条关系, 没有结构问题, 发布校验 (编译 + EXPLAIN) 通过")

    # ---------------------------------------------------------------- 2. 选中节点 / 关系
    x, y = node_xy(page, "ds.batch")
    page.mouse.click(x, y)
    detail = page.locator(".rel-detail")
    expect(detail).to_contain_text("生产批次")
    expect(detail).to_contain_text("引用 (多对一指向)")
    expect(detail).to_contain_text("被引用")
    detail.locator("a", has_text="物料").first.click()
    expect(detail).to_contain_text("关联字段")
    expect(detail).to_contain_text("多对一")
    print("✓ 单击数据集看到引用/被引用, 点关系看到关联字段与基数")

    # ---------------------------------------------------------------- 3. 拖拽连线: 销售代表 → 销售大区
    page.get_by_role("button", name="连线").click()
    expect(page.get_by_role("button", name=re.compile("连线中"))).to_be_visible()
    drag(page, "ds.sales_rep", "ds.region")
    drawer = page.get_by_role("dialog")
    expect(drawer).to_contain_text("销售代表")
    expect(drawer.get_by_label("关联数据集")).to_be_visible()
    expect(drawer.locator(".new-row")).to_contain_text("销售大区")
    # Demo 数据源没有扫描过表结构, 本表字段是输入框: 按目标主键同名猜出 region_id
    expect(drawer.get_by_label("本表字段")).to_have_value("region_id")
    expect(drawer.get_by_label("关联字段")).to_have_value("region_id")
    shot(page, "connect-prefilled")
    drawer.get_by_role("button", name="添加", exact=True).click()
    expect(page.get_by_text(re.compile("已添加关系"))).to_be_visible()
    page.keyboard.press("Escape")
    wait_graph(page, n0 + 1)
    expect(check).to_contain_text("没有发现结构问题")
    print("✓ 从 销售代表 拖到 销售大区: 预填目标与外键 region_id, 添加后图上多一条关系")

    # ---------------------------------------------------------------- 4. 跨数据源 → 报错
    page.get_by_role("button", name="连线").click()
    drag(page, "ds.deviation", "ds.customer")
    drawer = page.get_by_role("dialog")
    expect(drawer).to_contain_text("质量偏差")
    expect(drawer.get_by_label("本表字段")).to_have_value("customer_id")   # 猜的外键, 质量偏差表里其实没有, 这里只为制造跨库关系
    drawer.get_by_role("button", name="添加", exact=True).click()
    expect(page.get_by_text(re.compile("已添加关系")).last).to_be_visible()
    page.keyboard.press("Escape")
    wait_graph(page, n0 + 2)
    expect(check).to_contain_text("1 个错误")
    expect(check).to_contain_text("跨数据源 (mes → erp)")
    color = page.evaluate("() => document.querySelector('.rel-canvas').__graph.getEdgeData('rel.deviation__customer').style.stroke")
    assert color == "#E5484D", color
    shot(page, "cross-datasource-error")
    print("✓ 跨数据源的关系: 检查面板报错, 边标红")

    # ---------------------------------------------------------------- 5. 从错误跳到关系并删除; 删除第 3 步的关系
    check.locator(".issue", has_text="跨数据源").click()
    expect(detail).to_contain_text("质量偏差")
    expect(detail.locator(".ant-alert-error")).to_contain_text("跨数据源")
    detail.get_by_role("button", name="删除关系").click()
    page.locator(".ant-popconfirm").get_by_role("button", name="删除").click()
    expect(page.get_by_text("已废弃 (发布后生效)").first).to_be_visible()
    wait_graph(page, n0 + 1)
    expect(check).to_contain_text("没有发现结构问题")
    x, y = node_xy(page, "ds.sales_rep")
    page.mouse.click(x, y)
    detail.locator("a", has_text="销售大区").click()
    detail.get_by_role("button", name="删除关系").click()
    page.locator(".ant-popconfirm").get_by_role("button", name="删除").click()
    wait_graph(page, n0)
    print("✓ 从检查面板定位到出错的关系并删除; 测试加的关系都已删除, 回到起点")

    # ---------------------------------------------------------------- 6. 双击打开抽屉
    x, y = node_xy(page, "ds.customer")
    page.mouse.dblclick(x, y)
    expect(page.get_by_role("dialog")).to_contain_text("ds.customer")
    shot(page, "dblclick-drawer")
    page.keyboard.press("Escape")
    print("✓ 双击数据集打开编辑抽屉")


if __name__ == "__main__":
    main()
