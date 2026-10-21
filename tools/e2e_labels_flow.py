"""中文名称建议端到端验收 (01 §4):

准备 (接口): 登记数据源 e2e_lbl (指向 Demo ERP 库) → 扫描 → 选 customer / sales_rep 两张表生成草稿
  (这两张表和它们的字段都没有数据库注释, 生成的数据集与维度只能用英文表名、列名作名称)。
界面:
1. 数据集与关系页 → “补全中文名称 (N)” → 对话框列出英文名称的对象与模型建议 (带列类型与样本值)
2. 取消勾选一个, 再给它手工填名称 (自动重新勾选) → 采纳 → 名称写回工作区草稿, 按钮上的数量变少
3. 清理: 废弃生成的对象, 删除数据源 (这些草稿从未发布)
   (生成草稿的结果对话框里也有同一个入口, 只看本次生成的对象)

没有配置大模型时, 对话框提示 “没有配置大模型”, 脚本到此为止也算通过。

前置: Core (3000) + AI Plane (8100) + Demo 数据库已启动, 前端已编译。
运行: . /tmp/ai.env && python3 tools/e2e_labels_flow.py [--base http://localhost:3000] [--shots /tmp/e2e-labels] [--headed]
"""
import argparse
import json
import os
import re
import sys

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, os.path.dirname(__file__))
from e2e_metric_flow import api  # noqa: E402

CODE = "e2e_lbl"
TABLES = ["customer", "sales_rep"]


def cleanup(base):
    call = api(base, "admin")
    st = call("GET", "/semantic/structure")[1]
    ds = {d["ref"] for d in st["datasets"] if d["definition"].get("datasource") == CODE and d["status"] != "deprecated"}
    for kind, pred in [("relationships", lambda r: {r["definition"]["from"], r["definition"]["to"]} & ds),
                       ("dimensions", lambda d: d["definition"]["dataset"] in ds),
                       ("datasets", lambda d: d["ref"] in ds)]:
        for x in st[kind]:
            if x["status"] != "deprecated" and pred(x):
                call("POST", f"/semantic/objects/{x['ref']}/deprecate", {"revision": x["revision"]})
    for d in call("GET", "/datasources")[1]["items"]:
        if d["code"] == CODE:
            status, r = call("DELETE", f"/datasources/{d['id']}")
            assert status == 200, r


def prepare(base, pg):
    call = api(base, "admin")
    status, d = call("POST", "/datasources", {"code": CODE, "name": "E2E 名称建议", "type": "postgresql",
                                               "conn": {"host": pg["host"], "port": int(pg["port"]), "database": pg["database"],
                                                        "user": pg["user"]}, "password": pg["password"]})
    assert status in (200, 201), d
    status, r = call("POST", f"/datasources/{d['id']}/introspect?wait=true")
    assert status == 200, r
    tables = call("GET", f"/datasources/{d['id']}/tables")[1]["items"]
    ids = [t["id"] for t in tables if t["table_name"] in TABLES]
    status, r = call("POST", "/semantic/bootstrap", {"datasource_id": d["id"], "table_ids": ids})
    assert status == 200, r
    return r


def main():
    erp = json.loads(os.environ.get("ASKDATA_DATASOURCES", "{}")).get("erp", {})
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--shots", default="/tmp/e2e-labels")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    pg = {"host": erp.get("host", "localhost"), "port": erp.get("port", 5432), "database": erp.get("database", "demo_erp"),
          "user": erp.get("user", "postgres"), "password": erp.get("password", "")}
    os.makedirs(args.shots, exist_ok=True)
    cleanup(args.base)
    result = prepare(args.base, pg)
    english = [c for c in result["created"] if c["kind"] == "dimension" and not re.search(r"[一-鿿]", c["label"])]
    assert english, result["created"]
    print(f"· 准备: 登记 {CODE}, 生成 {len(result['created'])} 个草稿对象, 其中 {len(english)} 个维度是英文名称")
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
            flow(page, args.base, english, shot)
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


def flow(page, base, english, shot):
    page.goto(base + "/")
    page.get_by_label("用户名").fill("lisi")
    page.get_by_label("密码").fill("demo123")
    page.get_by_role("button", name="登录").click()
    page.get_by_role("menuitem", name="数据集与关系").click()
    button = page.get_by_role("button", name=re.compile(r"补全中文名称 \((\d+)\)"))
    expect(button).to_be_visible()
    n_before = int(re.search(r"\((\d+)\)", button.inner_text()).group(1))
    assert n_before >= len(english), (n_before, len(english))
    button.click()
    dlg = page.get_by_role("dialog", name="补全中文名称")
    expect(dlg.locator("tr.ant-table-row, .ant-alert-warning").first).to_be_visible(timeout=120000)
    if dlg.get_by_text("没有配置大模型").count():
        shot(page, "no-llm")
        print("· AI Plane 没有配置大模型: 对话框给出提示 (跳过采纳步骤)")
        return
    rows = dlg.locator("tr.ant-table-row")
    expect(rows.first).to_be_visible()
    n_rows = rows.count()
    # 取两行: 一行取消勾选, 一行手工改名
    first, second = english[0]["ref"], english[1]["ref"]
    name1 = dlg.get_by_label(f"名称 {first}")
    name2 = dlg.get_by_label(f"名称 {second}")
    suggested1 = name1.input_value()
    assert re.search(r"[一-鿿]", suggested1), suggested1
    shot(page, "suggestions")
    ok = dlg.get_by_role("button", name=re.compile(r"采纳 \d+ 个"))
    n_ok = int(re.search(r"(\d+)", ok.inner_text()).group(1))
    row2 = dlg.locator("tr.ant-table-row", has=page.get_by_label(f"名称 {second}"))
    row2.locator("input[type=checkbox]").uncheck()
    expect(ok).to_have_text(re.compile(rf"采纳 {n_ok - 1} 个"))
    name2.fill("E2E手工名称")                                  # 填了名称自动重新勾选
    expect(ok).to_have_text(re.compile(rf"采纳 {n_ok} 个"))
    ok.click()
    expect(page.get_by_text(re.compile(rf"已修改 {n_ok} 个名称"))).to_be_visible(timeout=30000)
    expect(dlg).to_have_count(0)
    after = page.get_by_role("button", name=re.compile(r"补全中文名称"))
    if n_before - n_ok > 0:
        expect(after).to_have_text(re.compile(rf"\({n_before - n_ok}\)"))
    else:
        expect(after).to_have_count(0)
    # 名称写回了工作区
    call = api(base, "lisi")
    o1 = call("GET", f"/semantic/objects/{first}")[1]["object"]
    o2 = call("GET", f"/semantic/objects/{second}")[1]["object"]
    assert o1["label"] == suggested1, o1
    assert o2["label"] == "E2E手工名称", o2
    shot(page, "applied")
    print(f"✓ 模型给出 {n_rows} 个建议 (如 {english[0]['label']} → {suggested1}); 取消一个、手工改一个, 采纳 {n_ok} 个, 名称写回草稿")


if __name__ == "__main__":
    main()
