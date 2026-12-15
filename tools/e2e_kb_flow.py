"""知识库端到端验收 (01 §7, 06 §3.10):

1. 建模师 (lisi) 在 “知识库” 页上传 Demo 资料 (Word / PDF / Excel / PPT 各一份, demo/kb/make_samples.py 生成),
   后台解析, 状态变为 “可用”; 检索测试命中 Excel 里的折扣规则; 预览 PDF 的片段 (按页, 去掉页眉页码) 并在片段中查找;
   把 PPT 的可见范围改为 “数据建模师”
2. 业务用户 (zhangwei, 业务分析师) 问数:
   - “一线城市出差住宿标准是多少” → 按资料回答 (600 元), 出处 差旅费用管理制度 · 第 1 页, 可展开原文
   - “新品上市有什么激励政策” → 答案只在 PPT 里, 而 PPT 对业务分析师不可见 → 不按资料回答
   - “今年的回款率是多少” → 没有这个指标而拒答, 拒答卡片附 “资料中的相关内容” (口径手册)
   - “今年华东大区的销售收入” → 照常查数
3. 建模师对口径手册 “提取口径建议” (需要大模型): 同义词 营业收入 → 销售收入 等; 只采纳同义词 → 写入工作区,
   同义词页能看到来源 “文档”; 指标候选 “回款率” → 新建指标 (名称与口径说明已预填)
4. 删除一份资料; 清理: 删除上传的资料与采纳的词条。

前置: Core (3000) + AI Plane (8100) + Demo 数据库已启动, 前端已编译。
运行: python3 tools/e2e_kb_flow.py [--base http://localhost:3000] [--shots /tmp/e2e-kb] [--headed]
"""
import argparse
import importlib.util
import os
import re
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, os.path.dirname(__file__))
from e2e_metric_flow import api  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("make_samples", os.path.join(ROOT, "demo/kb/make_samples.py"))
samples = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(samples)

TITLES = [os.path.splitext(n)[0] for n in (samples.DOCX, samples.PDF, samples.XLSX, samples.PPTX)]
WORDS = ["营业收入", "开票收入", "平均订单金额", "回款比例", "DSO"]


def cleanup(base, why):
    call = api(base, "lisi")
    status, r = call("GET", "/kb/documents")
    assert status == 200, r
    gone = [d for d in r["items"] if d["title"] in TITLES]
    for d in gone:
        call("DELETE", f"/kb/documents/{d['id']}")
    terms = [t for t in call("GET", "/semantic/terms?status=all")[1]["items"] if t["text"] in WORDS and t["source"] == "document"]
    for t in terms:
        call("DELETE", f"/semantic/terms/{t['id']}")
    if gone or terms:
        print(f"· {why}: 删除资料 {len(gone)} 份, 词条 {len(terms)} 条")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--shots", default="/tmp/e2e-kb")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    os.makedirs(args.shots, exist_ok=True)
    cleanup(args.base, "运行前清理")
    tmp = tempfile.mkdtemp(prefix="e2e-kb-")
    files = []
    for name, data in samples.samples().items():
        path = os.path.join(tmp, name)
        with open(path, "wb") as f:
            f.write(data)
        files.append(path)
    step = [0]

    def shot(page, name):
        step[0] += 1
        page.screenshot(path=f"{args.shots}/{step[0]:02d}-{name}.png")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        errors = []

        def new_page(user):
            ctx = browser.new_context(viewport={"width": 1440, "height": 960}, locale="zh-CN")
            page = ctx.new_page()
            page.on("console", lambda m: m.type == "error" and not m.text.startswith("Failed to load resource") and errors.append(m.text))
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(args.base + "/")
            page.get_by_label("用户名").fill(user)
            page.get_by_label("密码").fill("demo123")
            page.get_by_role("button", name="登录").click()
            expect(page.get_by_label("输入问题")).to_be_visible()
            return page

        try:
            lisi = new_page("lisi")
            manage(lisi, files, shot)
            zw = new_page("zhangwei")
            ask(zw, shot)
            suggest(lisi, shot)
            delete_one(lisi, shot)
        except Exception:
            for i, pg in enumerate(browser.contexts):
                for page in pg.pages:
                    page.screenshot(path=f"{args.shots}/failed-{i}.png")
            print("失败截图:", f"{args.shots}/failed-*.png")
            raise
        finally:
            cleanup(args.base, "运行后清理")
        browser.close()
    if errors:
        print("浏览器错误:", *errors, sep="\n  ")
        sys.exit(1)
    print("全部通过, 截图:", args.shots)


def manage(page, files, shot):
    page.get_by_role("menuitem", name="知识库").click()
    page.get_by_role("button", name="上传资料", exact=True).click()
    page.locator(".kb-upload input[type=file]").set_input_files(files)
    page.get_by_role("button", name="完成", exact=True).click()
    rows = page.locator("tr.ant-table-row")
    expect(rows).to_have_count(4, timeout=30000)
    for t in TITLES:
        expect(rows.filter(has_text=t)).to_contain_text("可用", timeout=120000)
    expect(rows.filter(has_text="差旅费用管理制度")).to_contain_text("3 页")
    expect(rows.filter(has_text="客户分级与折扣规则")).to_contain_text("2 个工作表")
    expect(rows.filter(has_text="2026年销售政策培训")).to_contain_text("5 张幻灯片")
    shot(page, "uploaded")
    print("✓ 上传 Word / PDF / Excel / PPT 四份资料, 后台解析后全部可用 (页数、工作表数、幻灯片数正确)")

    page.get_by_label("检索测试问题").fill("A级客户的折扣上限是多少")
    page.get_by_role("button", name="检索").click()
    first = page.locator(".kb-hit").first
    expect(first).to_contain_text("客户分级与折扣规则")
    expect(first).to_contain_text("相关")
    expect(first.locator("mark").first).to_be_visible()
    shot(page, "search")
    print("✓ 检索测试: “A级客户的折扣上限是多少” 命中 Excel 的客户分级表, 关键词高亮")

    page.get_by_role("button", name="差旅费用管理制度", exact=True).click()
    drawer = page.get_by_role("dialog", name="差旅费用管理制度")
    chunks = drawer.locator(".kb-chunk")
    expect(chunks).to_have_count(3)
    expect(chunks.first).to_contain_text("第 1 页")
    expect(chunks.first).to_contain_text("住宿费每人每晚不超过 600 元")
    expect(drawer).not_to_contain_text("内部制度")           # 每页重复的页眉已去掉
    drawer.get_by_label("在片段中查找").fill("餐补")
    expect(chunks).to_have_count(1)
    expect(chunks.first.locator("mark").first).to_have_text("餐补")
    shot(page, "preview")
    page.locator(".ant-drawer-close").click()
    print("✓ 预览 PDF: 按页切分、去掉页眉页码; 在片段中查找 “餐补”")

    page.get_by_role("button", name="编辑 2026年销售政策培训").click()
    dlg = page.get_by_role("dialog", name="编辑资料")
    dlg.get_by_label("编辑可见范围").click()
    page.locator(".ant-select-dropdown:visible .ant-select-item-option", has_text="数据建模师").click()
    dlg.get_by_label("编辑可见范围").press("Escape")          # 多选下拉不会自动收起, 先关掉再保存
    expect(page.locator(".ant-select-dropdown:visible")).to_have_count(0)
    expect(dlg).to_be_visible()
    dlg.get_by_role("button", name="保存").click()
    expect(page.locator("tr.ant-table-row", has_text="2026年销售政策培训")).to_contain_text("数据建模师")
    print("✓ PPT 的可见范围改为 “数据建模师”")


def last_turn(page):
    return page.locator(".turn").last


def ask_q(page, q):
    page.get_by_label("输入问题").fill(q)
    page.get_by_role("button", name="发送").click()
    turn = last_turn(page)
    expect(turn.locator(".question")).to_have_text(q)
    expect(turn.locator(".card-foot, .answer-card.ant-alert, .options")).to_be_visible(timeout=90000)
    return turn


def ask(page, shot):
    turn = ask_q(page, "一线城市出差住宿标准是多少")
    doc = turn.locator(".doc-answer")
    expect(doc).to_contain_text("依据资料回答")
    expect(doc.locator(".conclusion")).to_contain_text("600")
    expect(doc.locator("sup.cite").first).to_be_visible()
    src = doc.locator(".doc-sources .ant-collapse-item").first
    expect(src).to_contain_text("差旅费用管理制度")
    expect(src).to_contain_text("第 1 页")
    src.locator(".ant-collapse-header").click()
    expect(src.locator(".src-content")).to_contain_text("住宿费每人每晚不超过 600 元")
    expect(turn).not_to_contain_text("查看 SQL 与来源")
    shot(page, "doc-answer")
    print("✓ 业务用户问 “一线城市出差住宿标准是多少”: 按资料回答 (600 元), 出处 差旅费用管理制度 · 第 1 页, 可展开原文")

    turn = ask_q(page, "新品上市有什么激励政策")
    expect(turn.locator(".doc-answer")).to_have_count(0)
    expect(turn).not_to_contain_text("1.5 倍")
    print("✓ “新品上市有什么激励政策”: 答案只在限定给建模师的 PPT 里, 业务分析师得不到按资料的回答")

    turn = ask_q(page, "今年的回款率是多少")
    card = turn.locator(".answer-card.ant-alert")
    expect(card).to_contain_text("资料中的相关内容")
    expect(card.locator(".ant-collapse-item").first).to_contain_text("销售指标口径手册")
    shot(page, "related")
    print("✓ “今年的回款率是多少”: 没有这个指标而拒答, 附上口径手册里的相关内容")

    turn = ask_q(page, "今年华东大区的销售收入")
    expect(turn.locator(".conclusion")).to_contain_text("万元")
    expect(turn.locator(".doc-answer")).to_have_count(0)
    print("✓ 数据问题照常查数, 不受资料影响")


def suggest(page, shot):
    page.get_by_role("button", name="提取口径建议 销售指标口径手册").click()
    dlg = page.get_by_role("dialog", name="从资料提取口径建议")
    expect(dlg.locator(".kb-section, .ant-alert, .ant-result").first).to_be_visible(timeout=180000)
    if dlg.get_by_text("没有配置大模型").count():
        shot(page, "no-llm")
        print("· AI Plane 没有配置大模型: 对话框给出提示 (跳过采纳步骤)")
        dlg.get_by_role("button", name="关闭").click()
        return
    syn = dlg.get_by_label("说法 营业收入")
    expect(syn).to_be_visible()
    row = dlg.locator("tr.ant-table-row", has=page.get_by_label("说法 营业收入"))
    expect(row).to_contain_text("销售收入")
    expect(row).to_contain_text("销售指标口径手册")
    for cb in dlg.locator(".kb-def .ant-checkbox-input").all():  # 只采纳同义词: 口径说明不勾选
        if cb.is_checked():
            cb.uncheck()
    ok = dlg.get_by_role("button", name=re.compile(r"写入工作区 \(\d+\)"))
    n = int(re.search(r"\((\d+)\)", ok.inner_text()).group(1))
    assert n >= 1, n
    shot(page, "suggestions")
    ok.click()
    expect(page.get_by_text(re.compile(rf"已写入工作区 {n} 项"))).to_be_visible(timeout=30000)
    expect(dlg).to_have_count(0)
    print(f"✓ 提取口径建议: 同义词 营业收入 → 销售收入 等; 只采纳同义词, 写入工作区 {n} 项")

    page.get_by_role("menuitem", name="同义词").click()
    page.locator("#term-search").fill("营业收入")
    term = page.locator("tr.ant-table-row", has_text="营业收入")
    expect(term).to_contain_text("文档")
    expect(term).to_contain_text("销售收入")
    print("✓ 同义词页看到 “营业收入 → 销售收入”, 来源 “文档” (发布后生效)")

    page.get_by_role("menuitem", name="知识库").click()
    page.get_by_role("button", name="提取口径建议 销售指标口径手册").click()
    dlg = page.get_by_role("dialog", name="从资料提取口径建议")
    expect(dlg.locator(".kb-section, .ant-result").first).to_be_visible(timeout=180000)
    expect(dlg.get_by_label("说法 营业收入")).to_have_count(0)      # 已采纳的不再建议
    new = dlg.get_by_role("button", name="新建指标 回款率")
    if new.count():
        new.click()
        expect(page.locator("#f-label")).to_have_value("回款率")
        expect(page.locator("#f-deftext")).to_have_value(re.compile("当期实际回款金额"))
        shot(page, "new-metric")
        print("✓ 指标候选 “回款率” → 新建指标, 名称与口径说明已预填")
        page.get_by_role("menuitem", name="知识库").click()
        leave = page.get_by_role("dialog", name="放弃未保存的修改?")
        expect(leave).to_be_visible()                       # 预填后的新指标未保存, 离开时提示
        leave.get_by_role("button", name="放弃修改并离开").click()
        expect(page.locator("tr.ant-table-row").first).to_be_visible()
    else:
        dlg.get_by_role("button", name="关闭").click()
        print("· 模型这次没有给出 “回款率” 的指标候选 (跳过新建指标)")


def delete_one(page, shot):
    if page.get_by_role("menuitem", name="知识库").count():
        page.get_by_role("menuitem", name="知识库").click()
    rows = page.locator("tr.ant-table-row")
    expect(rows).to_have_count(4)
    page.get_by_role("button", name="删除 客户分级与折扣规则").click()
    page.locator(".ant-popconfirm").get_by_role("button", name="删除").click()
    expect(rows).to_have_count(3)
    print("✓ 删除一份资料")


if __name__ == "__main__":
    main()
