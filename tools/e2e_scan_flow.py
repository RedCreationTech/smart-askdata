"""后台扫描与表结构变化端到端验收 (06 §3.7):

准备: 在 Demo PostgreSQL 上建一个临时库 e2e_scan (visit / rep 两张表), 登记数据源 e2e_scan, 扫描并生成语义草稿 (接口)。
界面:
1. 数据源详情 → 在库里改表结构 (删字段 note、改 channel 类型、加字段、加表 product、删表 rep)
2. “重新扫描” → 后台扫描 (按钮显示 “扫描中…”) → 完成后自动弹出 “表结构变化”: 新增/删除的表与字段、类型变化,
   受影响的语义对象 (数据集 rep、维度 note/channel、关系 visit→rep) 与原因
3. 关闭后页面顶部提示最近一次扫描发现的变化; “扫描记录” 里有两次扫描 (首次扫描 + 本次)
4. “去处理” 跳到数据集页
清理: 废弃生成的对象, 删除数据源, 删除临时库。

前置: Core (3000) + AI Plane (8100) + Demo 数据库已启动, 前端已编译; 连接信息取 ASKDATA_DATASOURCES 的 erp (需要建库权限)。
运行: . /tmp/ai.env && python3 tools/e2e_scan_flow.py [--base http://localhost:3000] [--shots /tmp/e2e-scan] [--headed]
"""
import argparse
import json
import os
import re
import sys

import psycopg2
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, os.path.dirname(__file__))
from e2e_metric_flow import api  # noqa: E402

CODE = "e2e_scan"
DB = "e2e_scan"


class pg_conn:
    """psycopg2 连接 (autocommit, 建库/删库需要); with 语句结束时关闭。"""
    def __init__(self, pg, dbname):
        self.c = psycopg2.connect(host=pg["host"], port=int(pg["port"]), user=pg["user"], password=pg["password"], dbname=dbname)
        self.c.autocommit = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.c.close()

    def execute(self, sql):
        with self.c.cursor() as cur:
            cur.execute(sql)


def cleanup(base, pg):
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
    with pg_conn(pg, "postgres") as c:
        c.execute(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)")


def prepare(base, pg):
    with pg_conn(pg, "postgres") as c:
        c.execute(f"CREATE DATABASE {DB}")
    with pg_conn(pg, DB) as c:
        c.execute("""CREATE TABLE rep (rep_id int PRIMARY KEY, rep_name varchar(20));
                     CREATE TABLE visit (visit_id int PRIMARY KEY, rep_id int REFERENCES rep(rep_id), channel varchar(10),
                                         visit_date date, note text);
                     INSERT INTO rep VALUES (1, '张伟');
                     INSERT INTO visit VALUES (1, 1, '门诊', '2026-09-01', '首次拜访')""")
    call = api(base, "admin")
    status, d = call("POST", "/datasources", {"code": CODE, "name": "E2E 扫描测试库", "type": "postgresql",
                                               "conn": {"host": pg["host"], "port": int(pg["port"]), "database": DB, "user": pg["user"]},
                                               "password": pg["password"]})
    assert status in (200, 201), d
    status, s = call("POST", f"/datasources/{d['id']}/introspect?wait=true")
    assert status == 200 and s["status"] == "succeeded" and s["changes"] is None, s
    ids = [t["id"] for t in call("GET", f"/datasources/{d['id']}/tables")[1]["items"]]
    status, r = call("POST", "/semantic/bootstrap", {"datasource_id": d["id"], "table_ids": ids})
    assert status == 200, r
    return d, r


def alter(pg):
    with pg_conn(pg, DB) as c:
        c.execute("""ALTER TABLE visit DROP COLUMN note;
                     ALTER TABLE visit ALTER COLUMN channel TYPE varchar(40);
                     ALTER TABLE visit ADD COLUMN duration_min int;
                     CREATE TABLE product (product_id int PRIMARY KEY, product_name text);
                     ALTER TABLE visit DROP CONSTRAINT visit_rep_id_fkey;
                     DROP TABLE rep""")


def main():
    erp = json.loads(os.environ.get("ASKDATA_DATASOURCES", "{}")).get("erp", {})
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--shots", default="/tmp/e2e-scan")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    pg = {"host": erp.get("host", "localhost"), "port": erp.get("port", 5432), "user": erp.get("user", "postgres"),
          "password": erp.get("password", "")}
    os.makedirs(args.shots, exist_ok=True)
    cleanup(args.base, pg)
    d, boot = prepare(args.base, pg)
    print(f"· 准备: 临时库 {DB}, 登记数据源 {CODE}, 首次扫描, 生成 {len(boot['created'])} 个草稿对象")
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
            flow(page, args.base, pg, d, shot)
        except Exception:
            page.screenshot(path=f"{args.shots}/failed.png")
            print("失败截图:", f"{args.shots}/failed.png")
            raise
        finally:
            cleanup(args.base, pg)
        browser.close()
    if errors:
        print("浏览器错误:", *errors, sep="\n  ")
        sys.exit(1)
    print("全部通过, 截图:", args.shots)


def flow(page, base, pg, d, shot):
    page.goto(base + "/")
    page.get_by_label("用户名").fill("admin")
    page.get_by_label("密码").fill("demo123")
    page.get_by_role("button", name="登录").click()
    page.get_by_role("menuitem", name="数据源").click()
    page.locator("tr.ant-table-row", has_text=CODE).click()
    expect(page.locator(".page-title")).to_have_text("E2E 扫描测试库")

    alter(pg)
    page.get_by_role("button", name="重新扫描").click()
    page.locator(".ant-popconfirm").get_by_role("button", name="扫描").click()
    changes = page.get_by_role("dialog", name="表结构变化")
    expect(changes).to_be_visible(timeout=60000)
    expect(page.get_by_text(re.compile(r"扫描完成: 2 张表, \d+ 个字段; 表结构有 5 处变化, \d+ 个语义对象受影响"))).to_be_visible()
    expect(changes).to_contain_text("新增的表 (1)")
    expect(changes).to_contain_text("public.product")
    expect(changes).to_contain_text("删除的表 (1)")
    expect(changes).to_contain_text("public.rep")
    expect(changes).to_contain_text("visit.duration_min")
    expect(changes).to_contain_text("visit.note")
    expect(changes).to_contain_text("character varying(10) → character varying(40)")
    impacts = changes.locator("tr.ant-table-row")
    expect(impacts.filter(has_text="字段 note 已删除")).to_have_count(1)
    expect(impacts.filter(has=page.get_by_role("cell", name="表已删除", exact=True))).to_have_count(1)
    expect(impacts.filter(has_text="所在表已删除")).to_have_count(1)
    expect(impacts.filter(has_text="字段类型变化")).to_have_count(1)
    expect(impacts.filter(has_text="关联的表已删除")).to_have_count(1)
    shot(page, "schema-changes")
    print(f"✓ 后台重新扫描完成, 自动弹出表结构变化: 新增/删除的表与字段、类型变化, {impacts.count()} 个受影响的语义对象")

    changes.locator(".ant-modal-close").click()
    alert = page.locator(".page-alert", has_text="发现表结构变化")
    expect(alert).to_contain_text("新增 1 张表、删除 1 张表、新增 1 个字段、删除 1 个字段、1 个字段类型变化")
    alert.get_by_role("button", name="扫描记录").click()
    history = page.get_by_role("dialog", name="扫描记录")
    rows = history.locator("tr.ant-table-row")
    expect(rows).to_have_count(2)
    expect(rows.nth(1)).to_contain_text("首次扫描")
    expect(rows.nth(0)).to_contain_text("新增 1 张表")
    shot(page, "scan-history")
    rows.nth(0).get_by_role("button", name="看变化").click()
    changes = page.get_by_role("dialog", name="表结构变化")
    changes.locator("tr.ant-table-row", has_text="字段 note 已删除").get_by_role("button", name="去处理").click()
    expect(page).to_have_url(re.compile(r"#/model/datasets"))
    print("✓ 页面顶部提示最近一次扫描的变化; 扫描记录里有首次扫描与本次; “去处理” 跳到数据集页")


if __name__ == "__main__":
    main()
