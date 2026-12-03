#!/usr/bin/env python3
"""数据源清单走查: demo/semantic_model.json 声明的 10 个数据源, 在界面上是否一个不少、类型与地址正确、扫描到位。

    services/ai/.venv/bin/python tools/e2e_source_roster.py --base http://localhost:3100

只读走查 (不新建/不删除任何东西), 可以反复跑。地址按 tools/local/env.sh 的同一套环境变量推导,
所以它同时证明了 “渲染出的连接 → 元数据库 → 界面” 三段是一致的。
达梦 lims 期望是 “登记在清单里 + 状态如实报错”, 因为本机 (macOS) 装不上 dmPython。
"""
import argparse
import os
import re
import sys

from playwright.sync_api import expect, sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV = lambda k, d: os.environ.get(k, d)  # noqa: E731

PG_HOST, ZZ = ENV("PG_HOST", "127.0.0.1"), ENV("ZZ_HOST", "127.0.0.1")
SQLITE_FILE = ENV("ZZ_SQLITE_FILE", os.path.join(ROOT, "tools/local/.run/zz-sqlite.db"))

# (名称, 类型标签, 界面地址, 扫描到的表数); 表数为 0 = 只校验状态
EXPECT = [
    ("ERP/CRM 销售库", "PostgreSQL", f"{PG_HOST}:{ENV('PG_PORT', '55432')} / {ENV('ERP_DB', 'demo_erp')}", 9),
    ("MES/LIMS 生产质量库", "MySQL", f"{ENV('MYSQL_HOST', PG_HOST)}:{ENV('MYSQL_PORT', '53306')} / {ENV('MES_DB', 'demo_mes')}", 5),
    ("QMS 质量反馈库", "PostgreSQL", f"{PG_HOST}:{ENV('PG_PORT', '55432')} / {ENV('QMS_DB', 'demo_qms')}", 1),
    ("质量追溯知识图谱", "Neo4j 图数据库", f"{ENV('NEO4J_HOST', PG_HOST)}:{ENV('NEO4J_PORT', '57687')}", 18),
    ("SRM 供应商与采购库", "金仓 KingbaseES", f"{ZZ}:{ENV('ZZ_KES_PORT', '25432')} / {ENV('ZZ_DB', 'zz')}", 19),
    ("EAM 设备与能源库", "PostgreSQL", f"{ZZ}:{ENV('ZZ_PG_PORT', '15432')} / {ENV('ZZ_DB', 'zz')}", 16),
    ("WMS 仓储物流库", "MySQL", f"{ZZ}:{ENV('ZZ_MYSQL_PORT', '13306')} / {ENV('ZZ_DB', 'zz')}", 12),
    ("LIMS 检验实验室库", "达梦 DM8", f"{ZZ}:{ENV('ZZ_DM_PORT', '15236')} / SYSDBA", 0),
    ("批次追溯图谱 (靶实例)", "Neo4j 图数据库", f"{ZZ}:{ENV('ZZ_NEO4J_PORT', '17687')}", 15),
    ("HR 人员与培训台账", "SQLite 单文件库", SQLITE_FILE, 4),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--shots", default="/tmp/e2e-roster")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    os.makedirs(args.shots, exist_ok=True)

    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        page = browser.new_page(viewport={"width": 1600, "height": 1000}, locale="zh-CN")
        page.on("console", lambda m: m.type == "error" and not m.text.startswith("Failed to load resource")
                and errors.append(m.text))
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            page.goto(args.base + "/")
            page.get_by_label("用户名").fill("admin")
            page.get_by_label("密码").fill("demo123")
            page.get_by_role("button", name="登录").click()
            page.get_by_role("menuitem", name="数据源").click()

            # 卡片标题的数量、表格行数、清单声明的条目数三者一致
            head = page.locator(".ant-card-head-title", has_text="数据源").first
            expect(head).to_contain_text(f"{len(EXPECT)} 个", timeout=20000)
            rows = page.locator(".ant-table-tbody .ant-table-row")
            expect(rows).to_have_count(len(EXPECT))

            for name, kind, addr, tables in EXPECT:
                row = rows.filter(has_text=name)
                expect(row).to_have_count(1, timeout=10000)
                expect(row.locator(".ant-tag", has_text=kind)).to_have_count(1)
                # 地址整格比对: 图数据库没有库名, 不能留下多余的 "/ "
                cell = row.locator("td").nth(2).inner_text().strip()
                assert cell == addr, f"{name} 地址不符: 界面={cell!r} 期望={addr!r}"
                if tables:
                    expect(row).to_contain_text(str(tables))
                    print(f"✓ {name:<18} {kind:<16} {cell:<34} {tables} 张表")
                else:
                    expect(row).to_contain_text("连接失败")
                    print(f"✓ {name:<18} {kind:<16} {cell:<34} 状态=连接失败 (dmPython 未安装)")

            page.screenshot(path=f"{args.shots}/sources.png", full_page=True)

            # 打开一个靶库详情: 清单里的条目点得进去, 表结构确实采到了
            rows.filter(has_text="SRM 供应商与采购库").get_by_text("SRM 供应商与采购库").first.click()
            detail = page.locator(".page-head")
            expect(detail).to_contain_text("SRM 供应商与采购库")
            expect(detail).to_contain_text("可用")
            card = page.locator(".ant-card", has=page.get_by_role("tab", name="字段")).first
            # 金仓把未加引号的标识符折叠成大写, 所以 schema 前缀按大小写不敏感比对
            expect(card).to_contain_text(re.compile(r"public\.audit_record", re.IGNORECASE))
            expect(card).to_contain_text("→ supplier.supplier_code")   # 扫描时识别出的外键
            page.screenshot(path=f"{args.shots}/srm-detail.png", full_page=True)
            print("✓ 靶库详情: 表清单与字段可见 (金仓 KingbaseES)")
        except Exception:
            page.screenshot(path=f"{args.shots}/failed.png")
            print("失败截图:", f"{args.shots}/failed.png")
            raise
        finally:
            browser.close()

    if errors:
        print("浏览器错误:", *errors, sep="\n  ")
        return 1
    print(f"\n{len(EXPECT)}/{len(EXPECT)} 个数据源在界面可见, 截图: {args.shots}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
