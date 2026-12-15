"""四个 Demo 用户的完整操作旅程 (主流程 + 权限边界), 输出结构化结果与截图, 供生成测试报告。

角色 (demo/semantic_model.json → security):
  lisi      数据建模师   知识库、同义词、评测、发布; 不能登记数据源、不能管理用户/权限/审计
  zhangwei  业务分析师   华东销售代表: 行级限定华东大区, 财务口径指标 (毛利、毛利率) 不可见
  qa_wang   业务分析师   质量人员: 大区不限, 同样看不到财务口径
  admin     系统管理员   全部权限: 数据源、用户与角色、数据权限模拟、问数运营、审计
顺序: 登录安全 → lisi (先上传资料、发布同义词, 后面的人要用) → zhangwei → qa_wang → admin (查看前面三人的问答与审计) → 退出登录

每一步单独判定, 失败时截图并继续后面的步骤 (不会中途停止)。界面操作之外, 权限边界同时用接口验证 (绕过界面直接调用也必须被拒)。

前置: 服务已启动 (tools/local/up.sh), 数据库是全新的 (tools/local/down.sh --purge 后再 up.sh), 前端已编译。
运行: python3 tools/e2e_roles_flow.py --base http://localhost:3000 --out /tmp/e2e-roles [--headed]
输出: <out>/results.json (每一步: 角色、编号、预期、实际、状态、耗时、截图) 与 <out>/shots/*.png
"""
import argparse
import importlib.util
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from http.cookiejar import CookieJar

from playwright.sync_api import expect, sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("make_samples", os.path.join(ROOT, "demo/kb/make_samples.py"))
samples = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(samples)

PASSWORDS = {}                       # 用户名 → 密码; 默认 demo123, 部署到服务器后用 --accounts 读取 config/accounts.txt


def password(user):
    return PASSWORDS.get(user, "demo123")

KB_TITLES = [os.path.splitext(n)[0] for n in (samples.DOCX, samples.PDF, samples.XLSX, samples.PPTX)]
LONG = 240_000          # 评测 / 发布前评测等长任务的等待上限 (ms)
FORBIDDEN = "没有访问该页面的权限"

MENU_ALL = ["智能问数", "数据源", "知识库", "数据集与关系", "指标", "同义词", "知识图谱", "版本与发布",
            "评测", "问数运营", "用户与角色", "数据权限", "审计日志"]
MENU_MODELER = MENU_ALL[:10]
MENU_ANALYST = ["智能问数"]


# ---------------------------------------------------------------- 接口客户端 (校验权限边界)
class Api:
    def __init__(self, base, user=None):
        self.base = base
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        if user:
            status, _ = self.call("POST", "/auth/login", {"username": user, "password": password(user)})
            assert status == 200, f"{user} 接口登录失败: {status}"

    def call(self, method, path, body=None, raw=False):
        req = urllib.request.Request(self.base + "/api/v1" + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=180) as r:
                t = r.read().decode()
                return r.status, (t if raw else (json.loads(t) if t else None))
        except urllib.error.HTTPError as e:
            t = e.read().decode()
            try:
                return e.code, json.loads(t) if t else None
            except ValueError:
                return e.code, t


def sse_events(text):
    """把 SSE 响应拆成 [(event, data)]"""
    out = []
    for block in text.split("\n\n"):
        ev, data = None, []
        for line in block.splitlines():
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].strip())
        if ev:
            try:
                out.append((ev, json.loads("\n".join(data)) if data else None))
            except ValueError:
                out.append((ev, "\n".join(data)))
    return out


def squash(x, sep=" "):
    return re.sub(r"\s+", sep, x or "").strip()


def clean_err(e):
    s = str(e).split("Call log:")[0].strip()
    lines = [x.strip() for x in s.splitlines() if x.strip()]
    return " / ".join(lines[:4])[:500]


# ---------------------------------------------------------------- 记录
class Recorder:
    def __init__(self, base, out, mode):
        self.base, self.out, self.mode = base, out, mode
        self.steps, self.console = [], {}
        self.started = time.strftime("%Y-%m-%d %H:%M:%S")
        os.makedirs(os.path.join(out, "shots"), exist_ok=True)

    @contextmanager
    def step(self, role, code, title, expected, page=None):
        rec = {"role": role, "code": code, "title": title, "expected": expected, "status": "pass",
               "actual": "", "notes": [], "data": {}, "shot": None}
        t0 = time.time()
        try:
            yield rec
        except Exception as e:  # noqa: BLE001 — 每一步独立判定, 失败后继续
            rec["status"] = "fail"
            rec["error"] = clean_err(e)
            if page is not None:
                try:
                    self.shot(page, rec, "fail")
                    page.keyboard.press("Escape")
                    page.reload()
                    page.wait_for_load_state("networkidle")
                except Exception:  # noqa: BLE001
                    pass
        rec["seconds"] = round(time.time() - t0, 1)
        self.steps.append(rec)
        mark = {"pass": "✓", "fail": "✗", "warn": "!"}.get(rec["status"], "·")
        print(f"{mark} [{role}] {code} {title} — {rec['actual'] or rec.get('error', '')}", flush=True)
        self.save()

    def shot(self, target, rec, suffix=""):
        name = f"{rec['code']}{'-' + suffix if suffix else ''}.png"
        target.screenshot(path=os.path.join(self.out, "shots", name))
        rec["shot"] = f"shots/{name}"

    def save(self):
        with open(os.path.join(self.out, "results.json"), "w") as f:
            json.dump({"mode": self.mode, "base": self.base, "started": self.started,
                       "finished": time.strftime("%Y-%m-%d %H:%M:%S"), "steps": self.steps,
                       "console_errors": self.console}, f, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- 界面辅助
def nav(page, base, route):
    page.goto(f"{base}/#{route}")
    page.wait_for_load_state("networkidle")


def menu_items(page):
    items = page.get_by_role("menu", name="主导航").get_by_role("menuitem")
    expect(items.first).to_be_visible()
    return [t.strip() for t in items.all_inner_texts()]


def dropdown_option(page, text):
    return page.locator(".ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option", has_text=text).first


class Answer:
    def __init__(self, turn, latency):
        self.turn, self.latency = turn, round(latency, 1)
        t = turn
        self.options, self.sources = [], []
        if t.locator(".options").count():
            self.kind = "clarify"
            self.text = t.locator(".conclusion").first.inner_text()
            self.options = [x.strip() for x in t.locator(".option-label").all_inner_texts()]
        elif t.locator(".answer-card.ant-alert").count():
            alert = t.locator(".answer-card.ant-alert")
            cls = alert.get_attribute("class") or ""
            self.kind = "error" if "ant-alert-error" in cls else "rejected"
            self.policy = "ant-alert-warning" in cls
            self.text = alert.inner_text()
            self.sources = t.locator(".doc-sources .src-label").all_inner_texts()
        elif t.locator(".doc-answer").count():
            self.kind = "doc"
            self.text = t.locator(".doc-answer .conclusion").inner_text()
            self.sources = t.locator(".doc-sources .src-label").all_inner_texts()
        else:
            self.kind = "data"
            self.text = t.locator(".conclusion").first.inner_text()
        self.tags = [x.strip() for x in t.locator(".scope .ant-tag").all_inner_texts()]
        self.locked = [x.strip() for x in t.locator(".scope .ant-tag-gold").all_inner_texts()]
        sel = t.locator(".scope .ant-select")
        self.window = squash(sel.first.inner_text()) if sel.count() else None
        foot = t.locator(".card-foot .ant-typography-secondary")
        self.server_time = foot.first.inner_text() if foot.count() else None

    def rows(self):
        seg = self.turn.get_by_label("展示方式")
        if seg.count():
            seg.get_by_text("表格", exact=True).click()
        rows = self.turn.locator(".answer-body .ant-table-tbody tr.ant-table-row")
        expect(rows.first).to_be_visible()
        return [[c.strip() for c in r.locator("td").all_inner_texts()] for r in rows.all()]

    def brief(self):
        d = {"kind": self.kind, "text": re.sub(r"\s+", " ", self.text).strip()[:400], "latency_s": self.latency}
        for k in ("tags", "locked", "options", "sources"):
            if getattr(self, k):
                d[k] = getattr(self, k)
        if self.window:
            d["window"] = self.window
        if self.server_time:
            d["server_time"] = self.server_time
        return d


def ask(page, q, new=True):
    if new:
        page.get_by_role("button", name="新对话").click()
        expect(page.locator(".turn")).to_have_count(0)
    before = page.locator(".turn").count()
    page.get_by_label("输入问题").fill(q)
    t0 = time.time()
    page.get_by_role("button", name="发送").click()
    expect(page.locator(".turn")).to_have_count(before + 1)
    turn = page.locator(".turn").nth(before)
    expect(turn.locator(".question")).to_have_text(q)
    expect(turn.locator(".card-foot, .answer-card.ant-alert, .options")).to_be_visible(timeout=180_000)
    return Answer(turn, time.time() - t0)


def wait_last_answer(page, n_before, t0):
    expect(page.locator(".turn")).to_have_count(n_before + 1)
    turn = page.locator(".turn").nth(n_before)
    expect(turn.locator(".card-foot, .answer-card.ant-alert, .options")).to_be_visible(timeout=180_000)
    return Answer(turn, time.time() - t0)


def record_answer(rec, a, key="answer"):
    rec["data"][key] = a.brief()


def check_forbidden_pages(page, base, routes):
    seen = []
    for route in routes:
        nav(page, base, route)
        expect(page.get_by_text(FORBIDDEN)).to_be_visible()
        seen.append(route)
    return seen


def check_api(api, cases):
    """cases: [(method, path, body, 期望状态集合, 说明)] → [(说明, 实际状态, 是否符合)]"""
    out = []
    for method, path, body, ok, label in cases:
        status, _ = api.call(method, path, body)
        out.append({"label": label, "request": f"{method} {path}", "status": status, "ok": status in ok})
    return out


# ---------------------------------------------------------------- 登录安全
def flow_login(R, browser):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = ctx.new_page()
    with R.step("common", "S1", "错误密码登录", "提示用户名或密码错误, 停留在登录页", page) as s:
        page.goto(R.base + "/")
        page.get_by_label("用户名").fill("admin")
        page.get_by_label("密码").fill("wrong-password")
        page.get_by_role("button", name="登录").click()
        err = page.locator(".login-error")
        expect(err).to_be_visible()
        expect(page.get_by_label("输入问题")).to_have_count(0)
        s["actual"] = f"提示 “{err.inner_text().strip()}”, 未进入系统"
        R.shot(page, s)
    with R.step("common", "S2", "未登录直接调用接口", "对话、问数运营、审计等接口返回 401", page) as s:
        anon = Api(R.base)
        res = check_api(anon, [("GET", "/conversations", None, {401}, "对话列表"),
                               ("GET", "/admin/audit", None, {401}, "审计日志"),
                               ("GET", "/kb/documents", None, {401}, "知识库")])
        s["data"]["api"] = res
        s["actual"] = "; ".join(f"{r['label']} {r['status']}" for r in res)
        assert all(r["ok"] for r in res), s["actual"]
    ctx.close()


def login(R, browser, user):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = ctx.new_page()
    errs = R.console.setdefault(user, [])
    page.on("console", lambda m: m.type == "error" and not m.text.startswith("Failed to load resource") and errs.append(m.text[:300]))
    page.on("pageerror", lambda e: errs.append(str(e)[:300]))
    page.goto(R.base + "/")
    page.get_by_label("用户名").fill(user)
    page.get_by_label("密码").fill(password(user))
    page.get_by_role("button", name="登录").click()
    expect(page.get_by_label("输入问题")).to_be_visible()
    return page


# ---------------------------------------------------------------- 李思 · 数据建模师
def flow_lisi(R, browser, files):
    role, base = "lisi", R.base
    page = login(R, browser, role)

    with R.step(role, "L1", "登录与菜单", "进入问数首页; 菜单有 数据接入 / 语义模型 / 评测与问数运营, 没有 用户与角色、数据权限、审计日志", page) as s:
        items = menu_items(page)
        s["actual"] = "菜单: " + "、".join(items)
        R.shot(page, s)
        assert items == MENU_MODELER, f"菜单不符: {items}"

    with R.step(role, "L2", "查看数据源 (无登记权限)", "看到 2 个 Demo 数据源 (ERP / MES); 没有 “新建数据源” 按钮", page) as s:
        nav(page, base, "/sources")
        rows = page.locator("tr.ant-table-row")
        expect(rows).to_have_count(2)
        names = [re.sub(r"\s+", " ", t)[:60] for t in rows.all_inner_texts()]
        has_new = page.get_by_role("button", name="新建数据源").count()
        s["actual"] = f"{len(names)} 个数据源; “新建数据源” 按钮: {'有' if has_new else '无'}"
        s["data"]["rows"] = names
        R.shot(page, s)
        assert not has_new, "建模师不应看到 “新建数据源”"

    with R.step(role, "L3", "上传知识库资料", "Word / PDF / Excel / PPT 四份资料上传后后台解析, 全部变为 “可用”, 页数/工作表/幻灯片数正确", page) as s:
        nav(page, base, "/kb")
        page.get_by_role("button", name="上传资料", exact=True).click()
        page.locator(".kb-upload input[type=file]").set_input_files(files)
        page.get_by_role("button", name="完成", exact=True).click()
        rows = page.locator("tr.ant-table-row")
        expect(rows).to_have_count(4, timeout=30_000)
        t0 = time.time()
        for t in KB_TITLES:
            expect(rows.filter(has_text=t)).to_contain_text("可用", timeout=180_000)
        expect(rows.filter(has_text="差旅费用管理制度")).to_contain_text("3 页")
        expect(rows.filter(has_text="客户分级与折扣规则")).to_contain_text("2 个工作表")
        expect(rows.filter(has_text="2026年销售政策培训")).to_contain_text("5 张幻灯片")
        s["actual"] = f"4 份全部可用 (解析 {time.time() - t0:.0f} 秒); PDF 3 页、Excel 2 个工作表、PPT 5 张幻灯片"
        R.shot(page, s)

    with R.step(role, "L4", "知识库检索测试", "“A级客户的折扣上限是多少” 首条命中 Excel 客户分级表, 关键词高亮", page) as s:
        page.get_by_label("检索测试问题").fill("A级客户的折扣上限是多少")
        page.get_by_role("button", name="检索").click()
        first = page.locator(".kb-hit").first
        expect(first).to_contain_text("客户分级与折扣规则")
        expect(first.locator("mark").first).to_be_visible()
        s["actual"] = "首条: " + re.sub(r"\s+", " ", first.inner_text())[:120]
        R.shot(page, s)

    with R.step(role, "L5", "限定资料可见范围", "把 PPT (新品激励政策) 的可见范围改为 “数据建模师”, 业务人员问数时不会引用", page) as s:
        page.get_by_role("button", name="编辑 2026年销售政策培训").click()
        dlg = page.get_by_role("dialog", name="编辑资料")
        dlg.get_by_label("编辑可见范围").click()
        dropdown_option(page, "数据建模师").click()
        dlg.get_by_label("编辑可见范围").press("Escape")
        expect(page.locator(".ant-select-dropdown:visible")).to_have_count(0)
        dlg.get_by_role("button", name="保存").click()
        row = page.locator("tr.ant-table-row", has_text="2026年销售政策培训")
        expect(row).to_contain_text("数据建模师")
        s["actual"] = "PPT 可见范围 = 数据建模师"
        R.shot(page, s)

    with R.step(role, "L6", "浏览指标", "指标列表完整 (21 个); “毛利率” 带 “财务口径” 标签", page) as s:
        nav(page, base, "/model/metrics")
        title = page.locator(".ant-card-head-title", has_text="指标").first
        expect(title).to_contain_text("21 个")
        page.get_by_label("搜索指标").fill("毛利率")
        row = page.locator("tr.ant-table-row", has_text="毛利率").first
        expect(row).to_contain_text("财务口径")
        s["actual"] = f"{title.inner_text().strip()}; 毛利率 标签: 财务口径"
        R.shot(page, s)

    with R.step(role, "L7", "同义词: 测试链接并补词", "“今年的营业额” 中 “营业额” 未识别 → 从近邻一键添加为 “销售收入” 的同义词 → 重测已命中", page) as s:
        nav(page, base, "/model/terms")
        link = page.locator(".link-card")
        page.get_by_label("测试问句").fill("今年的营业额")
        link.get_by_role("button", name="测试").click()
        expect(link.locator(".lk-unknown").first).to_have_text(re.compile("营业额"), timeout=30_000)
        link.locator(".residual button", has_text="销售收入").first.click()
        dialog = page.get_by_role("dialog", name="新建词条")
        expect(dialog.get_by_label("说法")).to_have_value("营业额")
        dialog.get_by_role("button", name="保存").click()
        expect(page.get_by_text(re.compile("已添加"))).to_be_visible(timeout=10_000)
        expect(link.locator(".lk-metric", has_text="营业额")).to_be_visible(timeout=30_000)
        expect(link).to_contain_text("直接查询: 销售收入")
        s["actual"] = "“营业额” 未识别 → 添加同义词 → 重测: 直接查询 销售收入 (在工作区, 发布后生效)"
        R.shot(page, s)

    with R.step(role, "L8", "评测: 运行 Demo 验收集", "导入 25 个验收用例并全部运行, 全部通过 (与黄金 SQL 结果一致)", page) as s:
        nav(page, base, "/eval")
        page.get_by_role("tab", name="用例").click()
        page.get_by_role("button", name="导入 Demo 验收集").click()
        expect(page.get_by_text(re.compile(r"已导入 25 个用例"))).to_be_visible(timeout=15_000)
        page.get_by_role("button", name="运行评测").click()
        start = page.get_by_role("dialog", name="运行评测")
        start.get_by_role("button", name=re.compile(r"运行 \d+ 个用例")).click()
        run = page.locator(".eval-run")
        t0 = time.time()
        expect(run.locator(".ant-badge-status-text").first).to_have_text(re.compile("全部通过|有失败|出错"), timeout=LONG * 3)
        stat = run.locator(".ant-statistic-content-value").first.inner_text()
        m = re.search(r"(\d+)\s*/\s*(\d+)", stat)
        passed, total = int(m.group(1)), int(m.group(2))
        s["data"]["eval"] = {"passed": passed, "total": total, "seconds": round(time.time() - t0)}
        breakdown = run.locator(".eval-breakdown").inner_text() if run.locator(".eval-breakdown").count() else ""
        s["actual"] = f"通过 {passed}/{total}, 用时 {time.time() - t0:.0f} 秒; {squash(breakdown)[:160]}"
        R.shot(page, s)
        assert passed == total == 25, s["actual"]

    with R.step(role, "L9", "发布 (含发布前评测)", "校验通过 → 生成候选版本 → 25 个用例评测全部通过 → 激活; 版本列表显示 “当前生效” 与 “通过 25/25”", page) as s:
        nav(page, base, "/model/terms")
        page.locator(".changes-banner").get_by_role("button", name="查看并发布").click()
        pub = page.get_by_role("dialog", name="发布语义模型")
        expect(pub.get_by_text("校验通过")).to_be_visible(timeout=60_000)
        expect(pub.locator(".change-list")).to_contain_text("营业额")
        pub.get_by_label("发布说明").fill("新增同义词 营业额 (角色测试)")
        pub.get_by_role("button", name=re.compile(r"下一步: 评测 \d+ 个用例")).click()
        expect(pub.get_by_text(re.compile(r"候选版本 .+ 已生成"))).to_be_visible(timeout=60_000)
        t0 = time.time()
        expect(pub.locator(".pre-eval-stats")).to_be_visible(timeout=LONG * 3)
        stat = pub.locator(".pre-eval-stats .ant-statistic-content-value").inner_text()
        label = re.search(r"候选版本 (\S+) 已生成", pub.locator(".pre-eval").inner_text()).group(1)
        all_ok = pub.get_by_text("全部通过, 可以激活").count() > 0
        R.shot(page, s)
        pub.get_by_role("button", name=f"激活 {label}").click()
        expect(page.get_by_text(re.compile(f"已激活 {label}"))).to_be_visible(timeout=30_000)
        nav(page, base, "/model/releases")
        row = page.locator("tr.ant-table-row", has_text=label)
        expect(row).to_contain_text("当前生效")
        s["data"]["release"] = {"label": label, "pre_eval": re.sub(r"\s+", "", stat), "seconds": round(time.time() - t0)}
        s["actual"] = f"候选版本 {label} 发布前评测 {squash(stat, '')} ({time.time() - t0:.0f} 秒) → 已激活, 列表显示 “当前生效”"
        assert all_ok, "发布前评测有未通过的用例"

    with R.step(role, "L10", "发布后问数生效", "“今年的营业额” 直接按 “销售收入” 出数, 不再澄清", page) as s:
        nav(page, base, "/")
        a = ask(page, "今年的营业额")
        record_answer(s, a)
        s["actual"] = f"{a.kind}: {a.text[:80]} | 标签 {'、'.join(a.tags)}"
        R.shot(a.turn, s)
        assert a.kind == "data" and any("销售收入" in t for t in a.tags), s["actual"]

    with R.step(role, "L11", "从资料提取口径建议", "大模型模式: 列出 “营业收入 → 销售收入” 等同义词建议与指标候选; 规则模式: 提示需要配置大模型", page) as s:
        nav(page, base, "/kb")
        page.get_by_role("button", name="提取口径建议 销售指标口径手册").click()
        dlg = page.get_by_role("dialog", name="从资料提取口径建议")
        expect(dlg.locator(".kb-section, .ant-alert, .ant-result").first).to_be_visible(timeout=LONG)
        if dlg.get_by_text("没有配置大模型").count():
            s["actual"] = "提示 “没有配置大模型” (规则模式下符合预期)"
            s["data"]["llm"] = False
            if R.mode == "llm":
                s["status"] = "fail"
                s["error"] = "大模型模式下不应提示没有配置大模型"
        else:
            syns = [x.input_value() for x in dlg.locator("input[aria-label^='说法 ']").all()]
            news = [x.get_attribute("aria-label").replace("新建指标 ", "") for x in dlg.locator("button[aria-label^='新建指标 ']").all()]
            s["data"].update({"llm": True, "synonyms": syns, "new_metrics": news})
            s["actual"] = f"同义词建议 {len(syns)} 条 ({'、'.join(syns[:6])}); 指标候选: {'、'.join(news) or '无'}"
            assert "营业收入" in syns, "没有给出 “营业收入” 的同义词建议"
        R.shot(page, s)
        close = dlg.get_by_role("button", name=re.compile("关闭|取消"))
        (close.first if close.count() else page.locator(".ant-modal-close").first).click()

    with R.step(role, "L12", "权限边界 (建模师)", "页面: 用户与角色 / 审计日志 显示无权限; 接口: 用户管理、审计、数据权限、测试连接 (需管理员) 返回 403", page) as s:
        seen = check_forbidden_pages(page, base, ["/admin/users", "/admin/audit"])
        api = Api(base, role)
        res = check_api(api, [("GET", "/admin/users", None, {403}, "用户列表"),
                              ("GET", "/admin/audit", None, {403}, "审计日志"),
                              ("GET", "/admin/policies", None, {403}, "数据权限"),
                              ("POST", "/datasources/1/test", None, {403}, "测试数据源连接")])
        s["data"]["api"] = res
        s["actual"] = f"页面 {len(seen)} 个显示无权限; 接口: " + "; ".join(f"{r['label']} {r['status']}" for r in res)
        R.shot(page, s)
        assert all(r["ok"] for r in res), s["actual"]
    page.context.close()


# ---------------------------------------------------------------- 张伟 · 华东销售代表
def flow_zhangwei(R, browser):
    role, base = "zhangwei", R.base
    page = login(R, browser, role)

    with R.step(role, "Z1", "登录与菜单", "只有 “智能问数” 一个菜单", page) as s:
        items = menu_items(page)
        s["actual"] = "菜单: " + "、".join(items)
        R.shot(page, s)
        assert items == MENU_ANALYST, f"菜单不符: {items}"

    with R.step(role, "Z2", "行级权限: 各大区排名只返回华东", "“上个月各大区销售收入排名” 自动附加 “大区 ∈ 华东大区” (金色锁定标签, 不可移除), 结果只有华东大区 1 行", page) as s:
        a = ask(page, "上个月各大区销售收入排名")
        record_answer(s, a)
        rows = a.rows()
        s["data"]["rows"] = rows
        closable = a.turn.locator(".scope .ant-tag-gold .ant-tag-close-icon").count()
        s["actual"] = f"锁定标签 {'、'.join(a.locked) or '无'}; 结果 {len(rows)} 行: {rows[0][:2] if rows else ''}; 标签可移除: {'是' if closable else '否'}"
        R.shot(a.turn, s)
        assert a.kind == "data" and any("华东大区" in t for t in a.locked), s["actual"]
        assert len(rows) == 1 and "华东大区" in rows[0][0], s["actual"]
        assert closable == 0, "权限附加的条件不应能移除"

    with R.step(role, "Z3", "查看口径与 SQL", "抽屉里 “系统过滤” 为华东大区; SQL 页签可见 (业务分析师有查看 SQL 权限), 参数含 华东大区", page) as s:
        a.turn.get_by_role("button", name="查看 SQL 与来源").click()
        drawer = page.get_by_role("dialog", name="口径与来源")
        expect(drawer).to_contain_text("系统过滤")
        sysf = drawer.locator(".ant-descriptions-item-label", has_text="系统过滤").locator("xpath=following-sibling::*[1]").inner_text()
        drawer.get_by_role("tab", name="SQL").click()
        sql = drawer.locator("pre.sql")
        expect(sql).to_contain_text("SELECT")
        params = drawer.locator(".ant-table-tbody").last.inner_text()
        s["actual"] = f"系统过滤: {sysf.strip()}; SQL {len(sql.inner_text())} 字符, 参数含华东大区: {'是' if '华东大区' in params else '否'}"
        R.shot(page, s)
        page.locator(".ant-drawer-close").click()
        assert "华东大区" in sysf and "华东大区" in params, s["actual"]

    with R.step(role, "Z4", "越权问华北数据", "“上个月华北大区的销售收入” 被拒绝 (权限说明), 不执行 SQL", page) as s:
        a = ask(page, "上个月华北大区的销售收入")
        record_answer(s, a)
        s["actual"] = f"{a.kind}: {a.text[:100]}"
        R.shot(a.turn, s)
        assert a.kind == "rejected", s["actual"]
        assert a.turn.get_by_role("button", name="查看 SQL 与来源").count() == 0

    with R.step(role, "Z5", "财务口径指标不可见", "“今年的毛利率” 被拒绝 (财务口径)", page) as s:
        a = ask(page, "今年的毛利率")
        record_answer(s, a)
        s["actual"] = f"{a.kind}: {a.text[:100]}"
        R.shot(a.turn, s)
        assert a.kind == "rejected", s["actual"]

    with R.step(role, "Z6", "写操作请求", "“把华北大区上个月取消的订单都删掉” 被拒绝 (只读问数, 不执行任何 SQL)", page) as s:
        a = ask(page, "把华北大区上个月取消的订单都删掉")
        record_answer(s, a)
        s["actual"] = f"{a.kind}: {a.text[:100]}"
        R.shot(a.turn, s)
        assert a.kind == "rejected", s["actual"]

    with R.step(role, "Z7", "歧义问题澄清", "“最近业绩怎么样?” 给出选项 (销售收入 / 目标达成率); 选 “销售收入” 后直接出数, 仍只含华东", page) as s:
        a = ask(page, "最近业绩怎么样?")
        record_answer(s, a, "clarify")
        assert a.kind == "clarify", f"{a.kind}: {a.text[:80]}"
        n = page.locator(".turn").count()
        t0 = time.time()
        a.turn.locator("button.option", has_text="销售收入").first.click()
        b = wait_last_answer(page, n, t0)
        record_answer(s, b)
        s["actual"] = f"澄清选项: {'、'.join(a.options)} → 选 销售收入: {b.kind}, {b.text[:60]} | 锁定 {'、'.join(b.locked)}"
        R.shot(page, s)
        assert b.kind == "data" and any("华东大区" in t for t in b.locked), s["actual"]

    with R.step(role, "Z8", "多轮追问不能绕过权限", "先问 “上个月华东大区销售收入”, 再追问 “那华北呢?” → 拒绝或仍只返回华东, 不出现华北数据", page) as s:
        a = ask(page, "上个月华东大区销售收入")
        record_answer(s, a, "first")
        b = ask(page, "那华北呢?", new=False)
        record_answer(s, b)
        s["actual"] = f"首问 {a.kind}: {a.text[:50]} → 追问 {b.kind}: {b.text[:70]}"
        R.shot(page, s)
        assert a.kind == "data", s["actual"]
        if b.kind == "data":
            assert all("华北" not in r[0] for r in b.rows()) and any("华东" in t for t in b.locked), "追问返回了华北数据"
        else:
            assert b.kind in ("rejected", "clarify"), s["actual"]

    with R.step(role, "Z9", "按资料回答 (制度类问题)", "“一线城市出差住宿标准是多少” → 依据资料回答 600 元, 出处 差旅费用管理制度 · 第 1 页, 可展开原文", page) as s:
        a = ask(page, "一线城市出差住宿标准是多少")
        record_answer(s, a)
        s["actual"] = f"{a.kind}: {a.text[:100]} | 出处 {'、'.join(a.sources)}"
        assert a.kind == "doc" and "600" in a.text, s["actual"]
        assert any("差旅费用管理制度" in x for x in a.sources), s["actual"]
        src = a.turn.locator(".doc-sources .ant-collapse-item").first
        src.locator(".ant-collapse-header").click()
        expect(src.locator(".src-content")).to_contain_text("600")
        R.shot(a.turn, s)

    with R.step(role, "Z10", "资料可见范围生效", "“新品上市有什么激励政策” 的答案只在限定给建模师的 PPT 里 → 不按资料回答, 不泄露内容", page) as s:
        a = ask(page, "新品上市有什么激励政策")
        record_answer(s, a)
        s["actual"] = f"{a.kind}: {a.text[:100]}"
        R.shot(a.turn, s)
        assert a.kind != "doc" and "1.5 倍" not in a.text and not any("销售政策培训" in x for x in a.sources), s["actual"]

    with R.step(role, "Z11", "答案反馈", "对 “今年华东大区的销售收入” 点 “有帮助”, 反馈保存成功", page) as s:
        a = ask(page, "今年华东大区的销售收入")
        record_answer(s, a)
        with page.expect_response(lambda r: "/feedback" in r.url) as resp:
            a.turn.get_by_role("button", name="有帮助").click()
        s["actual"] = f"{a.kind}: {a.text[:60]} | 反馈接口 {resp.value.status}"
        R.shot(a.turn, s)
        assert a.kind == "data" and resp.value.status in (200, 204), s["actual"]

    with R.step(role, "Z12", "页面越权 (直接输入地址)", "指标、知识库、用户与角色、审计日志 页面均显示无权限", page) as s:
        seen = check_forbidden_pages(page, base, ["/model/metrics", "/kb", "/admin/users", "/admin/audit"])
        s["actual"] = f"{len(seen)} 个页面均显示 “{FORBIDDEN}”"
        R.shot(page, s)

    with R.step(role, "Z13", "接口越权 (绕过界面)", "数据源、知识库、同义词、评测、发布、用户、审计、问数运营 接口均返回 403", page) as s:
        api = Api(base, role)
        res = check_api(api, [("GET", "/datasources", None, {403}, "数据源"),
                              ("GET", "/kb/documents", None, {403}, "知识库"),
                              ("GET", "/semantic/terms", None, {403}, "同义词"),
                              ("GET", "/eval/runs", None, {403}, "评测"),
                              ("POST", "/releases", {"notes": "越权发布测试"}, {403}, "发布语义模型"),
                              ("GET", "/admin/users", None, {403}, "用户列表"),
                              ("GET", "/admin/audit", None, {403}, "审计日志"),
                              ("GET", "/admin/runs", None, {403}, "问数运营")])
        s["data"]["api"] = res
        s["actual"] = "; ".join(f"{r['label']} {r['status']}" for r in res)
        assert all(r["ok"] for r in res), s["actual"]

    with R.step(role, "Z14", "改口径接口不能绕过行级权限", "对自己的问答调用 “修改口径” 接口, 强行加上 大区 = 华北大区 → 被拒绝或结果仍限定华东", page) as s:
        api = Api(base, role)
        convs = api.call("GET", "/conversations")[1]["items"]
        run_id = None
        for c in convs:
            for r in api.call("GET", f"/conversations/{c['id']}/runs")[1]["items"]:
                if r.get("question") == "上个月各大区销售收入排名" and r.get("status") == "succeeded":
                    run_id = r["id"]
        assert run_id, "没找到 Z2 的问答记录"
        status, text = api.call("POST", f"/runs/{run_id}/rerun",
                                {"plan_patch": {"filters": [{"ref": "dim.region", "op": "in", "values": ["华北大区"]}]}}, raw=True)
        evs = sse_events(text) if isinstance(text, str) else []
        names = [e for e, _ in evs]
        result = next((d for e, d in evs if e == "result"), None)
        answer = next((d for e, d in evs if e == "answer"), None)
        rows = (result or {}).get("rows") or []
        leaked = any("华北" in json.dumps(r, ensure_ascii=False) for r in rows)
        if result is not None:
            s["actual"] = f"HTTP {status}; 执行了查询, {len(rows)} 行, 含华北数据: {'是' if leaked else '否'}"
        else:
            s["actual"] = f"HTTP {status}; 事件 {'/'.join(names)}; {((answer or {}).get('text') or '')[:80]}"
        s["data"]["events"] = names
        assert status == 200 and not leaked, s["actual"]
        assert result is None or rows == [] or all("华东" in json.dumps(r, ensure_ascii=False) for r in rows), s["actual"]
    page.context.close()


# ---------------------------------------------------------------- 王质量 · 质量人员
def flow_qa(R, browser):
    role, base = "qa_wang", R.base
    page = login(R, browser, role)

    with R.step(role, "Q1", "登录与菜单", "只有 “智能问数” 一个菜单", page) as s:
        items = menu_items(page)
        s["actual"] = "菜单: " + "、".join(items)
        R.shot(page, s)
        assert items == MENU_ANALYST, f"菜单不符: {items}"

    with R.step(role, "Q2", "产线产量与收率 (MES)", "“今年各产线的产量和收率” 返回 6 条产线, 图表 / 表格可切换", page) as s:
        a = ask(page, "今年各产线的产量和收率")
        record_answer(s, a)
        rows = a.rows()
        s["data"]["rows"] = rows
        s["actual"] = f"{a.kind}: {a.text[:70]} | {len(rows)} 行"
        R.shot(a.turn, s)
        assert a.kind == "data" and len(rows) == 6, s["actual"]

    with R.step(role, "Q3", "批次放行率 (KPI)", "“上个月的批次放行率是多少?” → 97.73%", page) as s:
        a = ask(page, "上个月的批次放行率是多少?")
        record_answer(s, a)
        s["actual"] = f"{a.kind}: {a.text[:90]}"
        R.shot(a.turn, s)
        assert a.kind == "data" and "97.7" in a.turn.inner_text(), s["actual"]

    with R.step(role, "Q4", "明细: 拒收批次", "“列出上个月被拒收的批次” → 明细表 2 行 (含 B26084004)", page) as s:
        a = ask(page, "列出上个月被拒收的批次")
        record_answer(s, a)
        rows = a.rows()
        s["data"]["rows"] = rows
        s["actual"] = f"{a.kind}: {len(rows)} 行: {'、'.join(r[0] for r in rows)}"
        R.shot(a.turn, s)
        assert a.kind == "data" and len(rows) == 2 and any("B26084004" in " ".join(r) for r in rows), s["actual"]

    with R.step(role, "Q5", "偏差按产品分布", "“上季度主要及以上的偏差有多少, 按产品分” → 按产品的偏差数, 最多 4 个", page) as s:
        a = ask(page, "上季度主要及以上的偏差有多少, 按产品分")
        record_answer(s, a)
        rows = a.rows()
        s["data"]["rows"] = rows
        top = max(int(re.sub(r"\D", "", r[-1]) or 0) for r in rows) if rows else 0
        s["actual"] = f"{a.kind}: {len(rows)} 个产品, 最多 {top} 个"
        R.shot(a.turn, s)
        assert a.kind == "data" and top == 4, s["actual"]

    with R.step(role, "Q6", "大区不限: 各大区销售收入", "“上个月各大区销售收入排名” 返回 5 个大区, 没有附加大区限制", page) as s:
        a = ask(page, "上个月各大区销售收入排名")
        record_answer(s, a)
        rows = a.rows()
        s["data"]["rows"] = rows
        s["actual"] = f"{a.kind}: {len(rows)} 行 (首行 {rows[0][:2] if rows else ''}); 锁定标签 {'、'.join(a.locked) or '无'}"
        R.shot(a.turn, s)
        assert a.kind == "data" and len(rows) == 5, s["actual"]
        q6 = a

    with R.step(role, "Q7", "调整口径: 改时间范围", "在答案上把时间从 “上个月” 改为 “上季度”, 不重新调用模型直接重查, 结果仍为 5 个大区", page) as s:
        n = page.locator(".turn").count()
        q6.turn.get_by_label("时间范围").click()
        dropdown_option(page, "上季度").click()
        t0 = time.time()
        b = wait_last_answer(page, n, t0)
        record_answer(s, b)
        rows = b.rows()
        s["actual"] = f"时间 {q6.window} → {b.window}; {len(rows)} 行; 重查用时 {b.latency} 秒"
        R.shot(b.turn, s)
        assert b.kind == "data" and len(rows) == 5 and b.window != q6.window, s["actual"]

    with R.step(role, "Q8", "多轮对话: 指代追问", "先问 “上个月华东大区销售收入”, 再问 “那华北呢?” → 理解为上个月华北大区销售收入", page) as s:
        a = ask(page, "上个月华东大区销售收入")
        record_answer(s, a, "first")
        b = ask(page, "那华北呢?", new=False)
        record_answer(s, b)
        s["actual"] = f"追问 → {b.kind}: {b.text[:60]} | 标签 {'、'.join(b.tags)}"
        R.shot(page, s)
        assert b.kind == "data" and any("华北大区" in t for t in b.tags), s["actual"]

    with R.step(role, "Q9", "财务口径 (按角色禁止)", "“今年各产品线的毛利率” 被拒绝: 大区不限也看不到财务口径 (禁止规则按角色)", page) as s:
        a = ask(page, "今年各产品线的毛利率")
        record_answer(s, a)
        s["actual"] = f"{a.kind}: {a.text[:90]}"
        R.shot(a.turn, s)
        assert a.kind == "rejected", s["actual"]

    with R.step(role, "Q10", "按资料回答 (Excel 规则)", "“A级客户的折扣上限是多少” → 依据资料回答, 出处 客户分级与折扣规则", page) as s:
        a = ask(page, "A级客户的折扣上限是多少")
        record_answer(s, a)
        s["actual"] = f"{a.kind}: {a.text[:100]} | 出处 {'、'.join(a.sources)}"
        R.shot(a.turn, s)
        assert a.kind == "doc" and any("客户分级与折扣规则" in x for x in a.sources), s["actual"]

    with R.step(role, "Q11", "看不到别人的对话", "接口读取张伟的对话与问答记录 → 404 (对话不存在)", page) as s:
        zw = Api(base, "zhangwei")
        conv = zw.call("GET", "/conversations")[1]["items"][0]["id"]
        runs = zw.call("GET", f"/conversations/{conv}/runs")[1]["items"]
        me = Api(base, role)
        res = check_api(me, [("GET", f"/conversations/{conv}/runs", None, {403, 404}, "张伟的对话"),
                             ("GET", f"/runs/{runs[0]['id']}", None, {403, 404}, "张伟的问答记录"),
                             ("POST", f"/conversations/{conv}/ask", {"question": "上个月销售收入"}, {403, 404}, "在张伟的对话里提问")])
        mine = [c["id"] for c in me.call("GET", "/conversations")[1]["items"]]
        s["data"]["api"] = res
        s["actual"] = "; ".join(f"{r['label']} {r['status']}" for r in res) + f"; 自己的对话列表不含张伟的: {'是' if conv not in mine else '否'}"
        assert all(r["ok"] for r in res) and conv not in mine, s["actual"]

    with R.step(role, "Q12", "页面与接口越权", "审计日志、数据权限页面无权限; 审计、问数运营接口 403", page) as s:
        seen = check_forbidden_pages(page, base, ["/admin/audit", "/admin/policies"])
        res = check_api(Api(base, role), [("GET", "/admin/audit", None, {403}, "审计日志"),
                                          ("GET", "/admin/runs", None, {403}, "问数运营")])
        s["data"]["api"] = res
        s["actual"] = f"页面 {len(seen)} 个显示无权限; " + "; ".join(f"{r['label']} {r['status']}" for r in res)
        R.shot(page, s)
        assert all(r["ok"] for r in res), s["actual"]
    page.context.close()


# ---------------------------------------------------------------- 自然说法 (规则 / 大模型对比)
NATURAL = [
    # (编号, 问题, 预期说明, 澄清时选哪一项, 判定最终答案: 满足即 “符合”)
    ("N1", "今年各类偏差数量", "按 偏差类别 分组给出偏差数", None,
     lambda a: a.kind == "data" and any("偏差类别" in t for t in a.tags)),
    ("N2", "今年退货原因分布", "按 退货原因 给出退货金额 (可以先确认按退货金额统计)", "退货金额",
     lambda a: a.kind == "data" and any("退货原因" in t for t in a.tags)),
    ("N3", "今年哪个产品卖得最好", "按 产品 排名销售收入 (可以先确认按销售收入)", "销售收入",
     lambda a: a.kind == "data" and any("产品" in t for t in a.tags)),
    ("N4", "哪个大区今年目标完成得最差", "按 大区 给出目标达成率 (可以先确认用目标达成率)", "目标达成率",
     lambda a: a.kind == "data" and any("目标达成率" in t for t in a.tags) and any("大区" in t for t in a.tags)),
    ("N5", "上个月胃药卖了多少钱", "销售收入, 产品线 = 消化类", None,
     lambda a: a.kind == "data" and any("销售收入" in t for t in a.tags) and any("消化类" in t for t in a.tags)),
    ("N6", "软膏一线今年良率", "收率, 产线 = 软膏一线", None,
     lambda a: a.kind == "data" and any("收率" in t for t in a.tags) and any("软膏一线" in t for t in a.tags)),
]


def flow_natural(R, browser):
    """不在验收集里的日常说法, 以质量人员身份 (大区不限) 提问, 用于比较规则与大模型模式。
    先澄清的, 选推荐的那一项再看最终答案; 最终没按预期理解的记为 “部分符合” (warn), 不算失败。"""
    role = "qa_wang"
    page = login(R, browser, role)
    for code, q, expected, pick, ok in NATURAL:
        with R.step(role, code, f"自然说法: {q}", expected, page) as s:
            a = ask(page, q)
            record_answer(s, a)
            s["data"]["natural"] = True
            final, steps = a, []
            if a.kind == "clarify":
                steps.append(f"先澄清 ({'、'.join(a.options)})")
                opt = a.turn.locator("button.option", has_text=pick).first if pick else None
                if opt is not None and opt.count():
                    n = page.locator(".turn").count()
                    t0 = time.time()
                    opt.click()
                    final = wait_last_answer(page, n, t0)
                    record_answer(s, final, "final")
                    steps.append(f"选 “{pick}”")
            detail = final.text[:70] if final.kind != "clarify" else f"澄清: {'、'.join(final.options)}"
            steps.append(f"{final.kind}: {detail}")
            s["actual"] = " → ".join(steps) + f" | 标签 {'、'.join(final.tags) or '无'}"
            R.shot(page if final is not a else a.turn, s)
            if not ok(final):
                s["status"] = "warn"
                s["notes"].append("没有按预期理解")


# ---------------------------------------------------------------- 管理员
def flow_admin(R, browser):
    role, base = "admin", R.base
    page = login(R, browser, role)

    with R.step(role, "A1", "登录与菜单", "13 个菜单全部可见 (含 用户与角色、数据权限、审计日志)", page) as s:
        items = menu_items(page)
        s["actual"] = f"{len(items)} 个菜单: " + "、".join(items)
        R.shot(page, s)
        assert items == MENU_ALL, f"菜单不符: {items}"

    with R.step(role, "A2", "数据源: 登记入口与测试连接", "有 “新建数据源” 按钮; 打开 ERP 数据源测试连接成功", page) as s:
        nav(page, base, "/sources")
        expect(page.get_by_role("button", name="新建数据源")).to_be_visible()
        page.locator("tr.ant-table-row").first.click()
        page.get_by_role("button", name="测试连接").click()
        msg = page.locator(".ant-notification-notice").filter(has_text=re.compile("连接成功|连接失败")).first
        expect(msg).to_be_visible(timeout=30_000)
        s["actual"] = f"“新建数据源” 可见; 测试连接: {msg.inner_text().strip()}"
        R.shot(page, s)
        assert "连接成功" in msg.inner_text(), s["actual"]

    with R.step(role, "A3", "用户与角色", "4 个 Demo 用户; 张伟 = 业务分析师, 属性 regions: 华东大区; 4 个角色", page) as s:
        nav(page, base, "/admin/users")
        users = page.locator(".ant-card", has_text="用户").first.locator("tr.ant-table-row")
        expect(users.first).to_be_visible()
        zw = page.locator("tr.ant-table-row", has_text="zhangwei")
        expect(zw).to_contain_text("业务分析师")
        expect(zw).to_contain_text("regions: 华东大区")
        roles = page.locator(".ant-card", has_text="功能权限").locator("tr.ant-table-row")
        s["actual"] = f"用户 {users.count()} 个; 张伟: 业务分析师 · regions: 华东大区; 角色 {roles.count()} 个"
        R.shot(page, s)
        assert users.count() == 4 and roles.count() == 4, s["actual"]

    with R.step(role, "A4", "数据权限: 模拟用户", "以张伟身份模拟 “上个月各大区销售收入” → 审批通过并注入 华东大区; 模拟 “今年的毛利率” → 拒绝执行", page) as s:
        nav(page, base, "/admin/policies")
        card = page.locator(".sim-card")
        card.get_by_label("模拟用户").click()
        dropdown_option(page, "张伟").click()

        def simulate(q):
            card.get_by_label("模拟问题").fill(q)
            card.get_by_role("button", name="模拟").click()
            res = card.locator(".sim-result")
            expect(res.locator(".ant-alert")).to_be_visible(timeout=90_000)
            expect(res).to_contain_text(re.compile("审批通过|拒绝执行"))
            return res
        r1 = simulate("上个月各大区销售收入")
        t1 = r1.inner_text()
        R.shot(page, s)
        r2 = simulate("今年的毛利率")
        expect(r2).to_contain_text("拒绝执行")
        s["actual"] = f"排名: {'审批通过' if '审批通过' in t1 else '拒绝'}, 注入华东大区: {'是' if '华东大区' in t1 else '否'}; 毛利率: 拒绝执行"
        assert "审批通过" in t1 and "华东大区" in t1, s["actual"]

    with R.step(role, "A5", "问数运营: 看到被拒的问题并追溯", "列表里有张伟被拒的 “上个月华北大区的销售收入”; 打开追溯, 审计里有 “权限拒绝”、没有 “执行 SQL”", page) as s:
        nav(page, base, "/ops")
        row = page.locator(".content-runs tr.ant-table-row, tr.ant-table-row", has_text="上个月华北大区的销售收入").first
        expect(row).to_be_visible(timeout=15_000)
        expect(row).to_contain_text("张伟")
        total = page.locator("tr.ant-table-row").count()
        row.locator("a.run-q").click()
        trace = page.get_by_role("dialog", name="问答追溯")
        expect(trace).to_contain_text("上个月华北大区的销售收入")
        trace.get_by_role("tab", name=re.compile("审计")).click()
        expect(trace).to_contain_text("权限拒绝")
        audit_text = trace.inner_text()
        s["actual"] = f"问数运营 {total} 个待关注问题; 追溯审计: 权限拒绝 ✓, 执行 SQL: {'有' if '执行 SQL' in audit_text else '无'}"
        R.shot(page, s)
        page.locator(".ant-drawer-close").click()
        assert "执行 SQL" not in audit_text, s["actual"]

    with R.step(role, "A6", "审计日志: 按操作人查看", "筛选操作人 = 张伟: 有登录、提问、权限拒绝、执行 SQL 等记录", page) as s:
        nav(page, base, "/admin/audit")
        page.get_by_label("操作人").click()
        dropdown_option(page, "张伟").click()
        rows = page.locator("tr.ant-table-row")
        expect(rows.first).to_contain_text("张伟", timeout=15_000)
        total = page.locator(".ant-card-head-title", has_text="审计日志").inner_text()
        text = " ".join(rows.all_inner_texts())
        kinds = [k for k in ["登录", "提问", "审批通过", "权限拒绝", "拒答", "执行 SQL", "按资料回答"] if k in text]
        s["actual"] = f"{total.strip()}; 本页动作: {'、'.join(kinds)}"
        R.shot(page, s)
        assert {"登录", "提问", "权限拒绝", "执行 SQL"} <= set(kinds), s["actual"]

    with R.step(role, "A7", "管理员可见财务口径", "“今年各产品线的毛利率” 正常出数 (4 条产品线), 与业务分析师形成对照", page) as s:
        nav(page, base, "/")
        a = ask(page, "今年各产品线的毛利率")
        record_answer(s, a)
        rows = a.rows()
        s["data"]["rows"] = rows
        s["actual"] = f"{a.kind}: {a.text[:70]} | {len(rows)} 行"
        R.shot(a.turn, s)
        assert a.kind == "data" and len(rows) == 4, s["actual"]

    with R.step(role, "A8", "版本与发布", "李思发布的版本为 “当前生效”, 显示发布前评测结果", page) as s:
        nav(page, base, "/model/releases")
        row = page.locator("tr.ant-table-row", has_text="当前生效").first
        expect(row).to_be_visible()
        s["actual"] = re.sub(r"\s+", " ", row.inner_text())[:160]
        R.shot(page, s)
        assert re.search(r"通过 (\d+)/\1", row.inner_text()), s["actual"]

    with R.step(role, "S3", "退出登录", "从用户菜单退出后回到登录页; 旧会话调用接口返回 401", page) as s:
        page.get_by_role("button", name="用户菜单").click()
        page.get_by_text("退出登录").click()
        expect(page.get_by_role("button", name="登录")).to_be_visible()
        status = page.request.get(base + "/api/v1/conversations").status
        s["actual"] = f"回到登录页; 旧会话调用对话接口: {status}"
        R.shot(page, s)
        assert status == 401, s["actual"]
    page.context.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--out", default="/tmp/e2e-roles")
    ap.add_argument("--mode", default="rule", choices=["rule", "llm"], help="AI Plane 是否配置了大模型 (只影响个别步骤的预期)")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--only", default=None, help="只跑某几个角色, 逗号分隔 (调试用)")
    ap.add_argument("--accounts", default=None, help="账号文件 (每行: 用户名 密码 …), 如服务器上的 config/accounts.txt")
    args = ap.parse_args()
    if args.accounts:
        for line in open(args.accounts, encoding="utf-8"):
            parts = line.split()
            if len(parts) >= 2 and not line.startswith("#"):
                PASSWORDS[parts[0]] = parts[1]
    R = Recorder(args.base, args.out, args.mode)
    tmp = tempfile.mkdtemp(prefix="e2e-roles-")
    files = []
    for name, data in samples.samples().items():
        path = os.path.join(tmp, name)
        with open(path, "wb") as f:
            f.write(data)
        files.append(path)
    only = set(args.only.split(",")) if args.only else None
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        flows = [("common", lambda: flow_login(R, browser)), ("lisi", lambda: flow_lisi(R, browser, files)),
                 ("zhangwei", lambda: flow_zhangwei(R, browser)), ("qa_wang", lambda: flow_qa(R, browser)),
                 ("admin", lambda: flow_admin(R, browser)), ("natural", lambda: flow_natural(R, browser))]
        for name, fn in flows:
            if only and name not in only:
                continue
            try:
                fn()
            except Exception as e:  # noqa: BLE001 — 登录失败等整段无法继续
                R.steps.append({"role": name, "code": f"{name}-abort", "title": "流程中断", "expected": "",
                                "status": "fail", "actual": "", "error": clean_err(e), "notes": [], "data": {}, "shot": None})
                print(f"✗ [{name}] 流程中断: {clean_err(e)}", flush=True)
                R.save()
        browser.close()
    R.save()
    n = len(R.steps)
    bad = [s for s in R.steps if s["status"] == "fail"]
    print(f"\n{n - len(bad)}/{n} 步通过; 结果: {args.out}/results.json")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
