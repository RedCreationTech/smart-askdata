"""功能演示录屏: 按分镜自动操作系统, 录下浏览器画面, 同时记录每条字幕的起止时间。

    python3 tools/video/record_demo.py --base http://localhost:3000 --out /tmp/demo-video [--password demo123]

输出: <out>/raw.webm (录屏)、<out>/cues.json (字幕: [{start, end, text}])、<out>/log.txt
前置: 全新的 Demo 数据 (tools/local/down.sh --purge && up.sh), 建议配置大模型 (DEEPSEEK_API_KEY)。
成片: python3 tools/video/make_music.py 与 tools/video/build_video.sh (见 tools/video/README.md)。
"""
import argparse
import contextlib
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import time

from playwright.sync_api import expect, sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_spec = importlib.util.spec_from_file_location("make_samples", os.path.join(ROOT, "demo/kb/make_samples.py"))
samples = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(samples)

W, H = 1600, 820                    # 画面 (成片底部另加 80 px 字幕条)

CURSOR_JS = r"""
(() => {
  const install = () => {
    if (document.getElementById('__demo_cursor')) return;
    const st = document.createElement('style');
    st.textContent = `@keyframes __ripple{from{transform:scale(.3);opacity:.9}to{transform:scale(1.7);opacity:0}}
      #__demo_cursor{position:fixed;left:-40px;top:-40px;width:26px;height:26px;z-index:2147483647;pointer-events:none}
      .__ripple{position:fixed;width:40px;height:40px;border-radius:50%;border:3px solid rgba(37,70,199,.85);
        z-index:2147483646;pointer-events:none;animation:__ripple .55s ease-out forwards}
      #__chapter{position:fixed;inset:0;z-index:2147483645;display:flex;flex-direction:column;align-items:center;
        justify-content:center;background:rgba(12,20,40,.92);color:#fff;font-family:"Noto Sans CJK SC",sans-serif;
        opacity:0;transition:opacity .45s ease}
      #__chapter.on{opacity:1}
      #__chapter .no{font-size:22px;letter-spacing:.3em;color:#8fa9ff;margin-bottom:18px}
      #__chapter .t{font-size:54px;font-weight:700;letter-spacing:.06em}
      #__chapter .s{font-size:22px;color:#c9d3ea;margin-top:18px;letter-spacing:.04em}`;
    document.documentElement.appendChild(st);
    const c = document.createElement('div');
    c.id = '__demo_cursor';
    c.innerHTML = '<svg width="26" height="26" viewBox="0 0 26 26"><path d="M4 2 L4 21 L9 16 L12.5 23.5 L15.5 22.2 L12 15 L19 15 Z" fill="#111827" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
    document.documentElement.appendChild(c);
    const pos = window.__demoPos || {x: -40, y: -40};
    c.style.left = pos.x + 'px'; c.style.top = pos.y + 'px';
    document.addEventListener('mousemove', e => {
      window.__demoPos = {x: e.clientX, y: e.clientY};
      c.style.left = (e.clientX - 3) + 'px'; c.style.top = (e.clientY - 2) + 'px';
    }, true);
    document.addEventListener('mousedown', e => {
      const r = document.createElement('div'); r.className = '__ripple';
      r.style.left = (e.clientX - 20) + 'px'; r.style.top = (e.clientY - 20) + 'px';
      document.documentElement.appendChild(r); setTimeout(() => r.remove(), 650);
    }, true);
    // 同步标记: 画面左下角 12 格黑白条 (成片时裁掉), 编码当前字幕序号与快进标志,
    // 后期从录像里读出每条字幕真正出现的时刻 (录像时间轴与脚本时钟并不一致)。
    const m = document.createElement('div');
    m.id = '__demo_mark';
    m.style.cssText = 'position:fixed;left:0;bottom:0;height:8px;width:384px;display:flex;z-index:2147483647;pointer-events:none';
    for (let i = 0; i < 12; i++) { const b = document.createElement('i'); b.style.cssText = 'flex:0 0 32px;height:8px;background:#000'; m.appendChild(b); }
    document.documentElement.appendChild(m);
    window.__demoMark = (code, ff) => {
      const bits = [1, ff ? 1 : 0];
      for (let k = 8; k >= 0; k--) bits.push((code >> k) & 1);
      bits.push(0);
      [...m.children].forEach((b, i) => { b.style.background = bits[i] ? '#fff' : '#000'; });
      window.name = 'demo:' + code + ':' + (ff ? 1 : 0);
    };
    const saved = /^demo:(\d+):(\d)$/.exec(window.name || '');
    window.__demoMark(saved ? +saved[1] : 0, saved ? +saved[2] : 0);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', install); else install();
})();
"""

CARD_CSS = """
body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
  background:radial-gradient(1200px 600px at 20% 10%,#2446c7 0%,#14286e 45%,#0b1638 100%);
  font-family:"Noto Sans CJK SC",sans-serif;color:#fff;overflow:hidden}
.wrap{width:1180px}
.brand{display:flex;align-items:center;gap:16px;font-size:26px;letter-spacing:.08em;color:#c7d4ff}
.logo{width:48px;height:48px;border-radius:12px;background:#fff;color:#2446c7;display:flex;align-items:center;
  justify-content:center;font-weight:800;font-size:28px}
h1{font-size:76px;margin:34px 0 10px;letter-spacing:.04em}
.sub{font-size:30px;color:#dbe4ff}
.pts{display:flex;gap:18px;margin-top:48px;flex-wrap:wrap}
.pt{border:1px solid rgba(255,255,255,.28);border-radius:999px;padding:10px 22px;font-size:22px;color:#eef2ff}
.foot{margin-top:60px;font-size:18px;color:#9fb0dd;letter-spacing:.06em}
"""


class Demo:
    def __init__(self, page, base, password, out):
        self.page, self.base, self.password, self.out = page, base, password, out
        self.t0 = time.monotonic()
        self.cues = []
        self.cur = None             # (start, text, min_seconds, chapter, scene)
        self.scene = None
        self.code, self.ff = 0, 0   # 画面同步标记: 当前字幕序号 (从 1 开始, 0 表示无字幕)、是否可快进
        self.log = open(os.path.join(out, "log.txt"), "w")
        self.x, self.y = W / 2, H / 2

    # ------------------------------------------------------------ 时间与字幕
    def now(self):
        return time.monotonic() - self.t0

    def _mark(self):
        try:
            self.page.evaluate("([c, f]) => { window.name = 'demo:' + c + ':' + f; if (window.__demoMark) window.__demoMark(c, f); }",
                               [self.code, self.ff])
        except Exception:  # noqa: BLE001   页面正在跳转: 新页面由 window.name 恢复标记
            pass

    def say(self, text, hold=None, chapter=None):
        """切换字幕。上一条至少显示到读完 (每字约 0.2 秒, 最少 2.5 秒)。"""
        self._close()
        if text:
            need = hold if hold is not None else max(2.5, len(text) * 0.2)
            self.cur = (self.now(), text, need, chapter, self.scene)
            self.code = len(self.cues) + 1
            self._mark()
        self._p(f"[{self.now():7.1f}] 字幕: {text}")

    def _close(self):
        if self.cur:
            self._settle()
            start, text, need, chapter, scene = self.cur
            cue = {"start": round(start, 2), "end": round(self.now(), 2), "text": text, "scene": scene, "min": need}
            if chapter:
                cue["chapter"] = chapter
            self.cues.append(cue)
            self.cur = None
            self.code = 0
            self._mark()

    def _settle(self):
        """等当前字幕显示满最短阅读时间。"""
        if self.cur:
            shown = self.now() - self.cur[0]
            if shown < self.cur[2]:
                time.sleep(self.cur[2] - shown)

    @contextlib.contextmanager
    def fast(self):
        """标记一段等待 (评测、解析、大模型调用等): 成片里超过 4 秒的部分加速播放, 并显示 “快进”。"""
        self._settle()
        self.ff = 1
        self._mark()
        t = self.now()
        try:
            yield
        finally:
            self.ff = 0
            self._mark()
            self._p(f"[{self.now():7.1f}] 快进段 {self.now() - t:.1f} 秒")

    def wait(self, s):
        time.sleep(s)

    def _p(self, msg):
        print(msg, flush=True)
        self.log.write(msg + "\n")
        self.log.flush()

    # ------------------------------------------------------------ 光标与操作
    def move(self, x, y, dur=0.55):
        n = max(8, int(dur * 40))
        x0, y0 = self.x, self.y
        for i in range(1, n + 1):
            t = i / n
            e = t * t * (3 - 2 * t)                     # 缓入缓出
            self.page.mouse.move(x0 + (x - x0) * e, y0 + (y - y0) * e)
            time.sleep(dur / n)
        self.x, self.y = x, y

    def point(self, loc, dur=0.55):
        loc.scroll_into_view_if_needed()
        box = loc.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        self.move(x, y, dur)
        return x, y

    def click(self, loc, after=0.6):
        loc.wait_for(state="visible", timeout=30_000)
        x, y = self.point(loc)
        time.sleep(0.12)
        self.page.mouse.click(x, y)
        time.sleep(after)

    def type(self, loc, text, delay=75, click=True):
        if click:
            self.click(loc, after=0.2)
        loc.press_sequentially(text, delay=delay)
        if loc.input_value() != text:                       # 保险: 输入框偶尔丢字时补全
            loc.fill(text)
        time.sleep(0.35)

    def menu(self, name):
        self.click(self.page.get_by_role("menuitem", name=name), after=1.2)

    def hover(self, loc, dur=0.6):
        self.point(loc, dur)

    def scroll(self, dy, steps=8, pause=0.6):
        for _ in range(steps):
            self.page.mouse.wheel(0, dy / steps)
            time.sleep(0.04)
        time.sleep(pause)

    # ------------------------------------------------------------ 卡片
    def chapter(self, no, title, sub, secs=3.2):
        self.say(f"{title}: {sub}", hold=secs, chapter=f"{no} · {title}")
        self.page.evaluate("""([no, t, s]) => {
            const d = document.createElement('div'); d.id = '__chapter';
            d.innerHTML = `<div class="no">${no}</div><div class="t">${t}</div><div class="s">${s}</div>`;
            document.documentElement.appendChild(d); requestAnimationFrame(() => d.classList.add('on'));
        }""", [no, title, sub])
        time.sleep(secs)
        self.page.evaluate("() => { const d = document.getElementById('__chapter'); if (d) { d.classList.remove('on'); setTimeout(() => d.remove(), 500); } }")
        self._close()                   # 标题卡的字幕随卡片一起消失
        time.sleep(0.6)

    def card(self, html):
        self.page.set_content(f"<html><head><meta charset='utf-8'><style>{CARD_CSS}</style></head><body>{html}</body></html>")
        self.page.add_script_tag(content=CURSOR_JS)
        # 封面/结尾卡片上不显示光标 (新页面的首个 mousemove 会把它放到左上角)
        self.page.evaluate("() => { const c = document.getElementById('__demo_cursor'); if (c) c.style.visibility = 'hidden'; }")
        self._mark()

    # ------------------------------------------------------------ 问数
    def ask(self, q, new=True, read=3.0):
        if new:
            self.click(self.page.get_by_role("button", name="新对话"), after=0.5)
            expect(self.page.locator(".turn")).to_have_count(0)
        before = self.page.locator(".turn").count()
        self.type(self.page.get_by_label("输入问题"), q)
        self.click(self.page.get_by_role("button", name="发送"), after=0.2)
        turn = self.page.locator(".turn").nth(before)
        with self.fast():
            expect(turn.locator(".card-foot, .answer-card.ant-alert, .options")).to_be_visible(timeout=120_000)
        time.sleep(0.5)
        self.show(turn)
        time.sleep(read)
        return turn

    def show(self, loc):
        """把答案卡片滚到可见 (卡片顶部靠上)。"""
        self.page.evaluate("(el) => el.scrollIntoView({behavior: 'smooth', block: 'start'})", loc.element_handle())
        time.sleep(0.8)

    def last_turn(self):
        return self.page.locator(".turn").last

    def login(self, user, who):
        self.say(f"用{who}的账号登录。")
        self.type(self.page.get_by_label("用户名"), user, delay=90)
        self.type(self.page.get_by_label("密码"), self.password, delay=60)
        self.click(self.page.get_by_role("button", name="登录"), after=0.3)
        expect(self.page.get_by_role("button", name="用户菜单")).to_be_visible(timeout=30_000)
        time.sleep(0.8)
        if not self.page.get_by_label("输入问题").is_visible():      # 退出前停留的页面会保留, 回到问数首页
            self.menu("智能问数")
        expect(self.page.get_by_label("输入问题")).to_be_visible(timeout=30_000)
        time.sleep(1.2)

    def logout(self):
        self._close()                   # 上一条字幕到此结束, 不带到登录页
        self.click(self.page.get_by_role("button", name="用户菜单"), after=0.6)
        self.click(self.page.get_by_role("menuitem", name="退出登录"), after=1.0)
        expect(self.page.get_by_role("button", name="登录")).to_be_visible()
        self.page.evaluate("() => { location.hash = '#/'; }")     # 下一位用户从问数首页开始
        time.sleep(0.5)

    def close_drawer(self):
        self.click(self.page.locator(".ant-drawer-close").last, after=0.8)

    def option(self, text):
        return self.page.locator(".ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option", has_text=text).first


# ================================================================ 分镜
def intro(d):
    d.card("""<div class="wrap"><div class="brand"><div class="logo">问</div>红创智能问数 · 企业语义数据助手</div>
      <h1>用业务语言问数据</h1><div class="sub">统一的指标口径 · 可追溯的答案 · 按权限可见的数据</div>
      <div class="pts"><span class="pt">智能问数</span><span class="pt">知识库</span><span class="pt">语义模型</span>
      <span class="pt">数据接入</span><span class="pt">评测</span><span class="pt">权限与审计</span></div>
      <div class="foot">功能演示 · Demo 数据来自虚构的 “示例药业”</div></div>""")
    d.wait(1.5)                         # 录屏刚启动时的前几帧不可靠, 先停留片刻
    d.say("红创智能问数: 让业务人员用自己的话查数据, 答案口径统一、可以追溯, 并且按权限可见。", hold=5.5)
    d.say("下面用一家虚构的医药企业 “示例药业” 演示全部功能: 它有 ERP 销售库和 MES 生产质量库两套系统。", hold=5.5)
    d._close()                          # 开场字幕在封面上读完再进入系统


def ch_ask(d):
    p = d.page
    p.goto(d.base + "/")
    expect(p.get_by_role("button", name="登录")).to_be_visible()
    d.login("admin", "管理员")
    d.chapter("第一部分", "智能问数", "结论先行, 口径随行")
    d.say("首页给出常用问题示例, 也可以直接输入。先问一个排名类问题。")
    turn = d.ask("上个月各大区销售收入排名", read=0.5)
    d.say("几秒钟就给出结论和图表: 华南大区排第一。")
    d.wait(1.5)
    d.hover(turn.locator(".scope"))
    d.say("结论下面的标签写明了口径: 用的哪个指标、什么时间范围、按什么分组。鼠标停在指标上能看到定义。")
    d.hover(turn.locator(".tag.metric").first)
    d.wait(2.5)
    d.say("图表和表格可以一键切换。")
    d.click(turn.get_by_label("展示方式").get_by_text("表格", exact=True), after=2.0)
    d.click(turn.get_by_label("展示方式").get_by_text("图表", exact=True), after=1.0)
    d.say("时间范围可以直接在答案上改, 系统按已经确定的口径重新查询, 不需要重新提问。")
    d.click(turn.get_by_label("时间范围"), after=0.8)
    d.click(d.option("上季度"), after=0.5)
    t2 = d.last_turn()
    with d.fast():
        expect(t2.locator(".card-foot")).to_be_visible(timeout=60_000)
    d.show(t2)
    d.wait(2.5)
    d.say("每个答案都能追溯来源。打开 “查看 SQL 与来源”。")
    d.click(t2.get_by_role("button", name="查看 SQL 与来源"), after=1.2)
    drawer = p.get_by_role("dialog", name="口径与来源")
    d.say("口径页列出指标定义、时间、用户过滤、系统按权限附加的过滤, 以及所用的语义模型版本。")
    d.wait(1.0)
    d.click(drawer.get_by_role("tab", name="SQL"), after=0.5)
    d.say("SQL 页是实际执行的语句和参数: 由语义模型编译生成, 只读执行, 并且自动加上行数上限。")
    d.wait(1.5)
    d.click(drawer.get_by_role("tab", name="理解过程"), after=0.5)
    d.say("理解过程说明问题里的每个词链接到了哪个指标或维度, 以及是通过词典还是向量相似度找到的。")
    d.wait(1.0)
    d.close_drawer()

    d.say("趋势类问题自动用折线图展示。")
    d.ask("今年每个月的销售收入趋势", read=2.5)
    d.say("同比、环比、占比这类对比计算, 一句话就能问。")
    d.ask("上个月华东大区各产品线销售收入同比", read=3.0)
    d.say("还可以接着追问。只说 “那华北呢?”, 系统会沿用上一问的指标、时间和对比方式, 只换掉大区。")
    d.ask("那华北呢?", new=False, read=3.0)

    d.say("问题有歧义时, 系统先请用户选口径, 而不是替用户猜。")
    turn = d.ask("最近业绩怎么样?", read=1.5)
    d.say("选择 “销售收入” 后直接出数, 不会再调用一次大模型。")
    n = p.locator(".turn").count()
    d.click(turn.locator("button.option", has_text="销售收入").first, after=0.3)
    t = p.locator(".turn").nth(n)
    with d.fast():
        expect(t.locator(".card-foot")).to_be_visible(timeout=60_000)
    d.show(t)
    d.wait(2.5)

    d.say("指标库里没有的日常说法, 由大模型找出最接近的口径, 请用户确认后再查。")
    turn = d.ask("哪个大区今年目标完成得最差", read=2.0)
    opt = turn.locator("button.option").first
    if opt.count():
        n = p.locator(".turn").count()
        d.click(opt, after=0.3)
        t = p.locator(".turn").nth(n)
        with d.fast():
            expect(t.locator(".card-foot, .answer-card.ant-alert")).to_be_visible(timeout=90_000)
        d.show(t)
        d.say("确认用 “目标达成率” 之后给出答案: 华北大区完成得最差。")
        d.wait(2.0)

    d.say("生产质量数据来自另一套 MySQL 系统, 问法完全一样。")
    d.ask("今年各产线的产量和收率", read=3.0)
    d.say("也可以查明细记录, 比如上个月被拒收的批次。")
    turn = d.ask("列出上个月被拒收的批次", read=2.0)
    d.say("觉得答案有用或没用, 都可以直接反馈; 差评会进入 “问数运营” 页面跟进。")
    d.click(turn.get_by_role("button", name="有帮助"), after=1.5)

    d.say("系统有明确的边界。指标库里没有的指标, 不会临时编造口径, 而是说明原因并推荐相近的问题。")
    d.ask("我们的市场份额是多少?", read=3.0)
    d.say("问数系统只读, 任何修改数据的请求都会被拒绝, 也不会执行 SQL。")
    d.ask("把华北大区上个月取消的订单都删掉", read=2.5)


def ch_kb(d):
    p = d.page
    d.chapter("第二部分", "知识库", "制度、手册、培训资料也能问")
    d.menu("知识库")
    d.say("知识库用来补充数据以外的知识: 支持 PDF、Word、Excel、PPT。把四份 Demo 资料拖进来上传。")
    tmp = tempfile.mkdtemp(prefix="demo-kb-")
    files = []
    for name, data in samples.samples().items():
        path = os.path.join(tmp, name)
        with open(path, "wb") as f:
            f.write(data)
        files.append(path)
    p.get_by_role("button", name="上传资料", exact=True).click()
    d.hover(p.locator(".kb-upload"))
    p.locator(".kb-upload input[type=file]").set_input_files(files)
    p.get_by_role("button", name="完成", exact=True).click()
    rows = p.locator("tr.ant-table-row")
    expect(rows).to_have_count(4, timeout=30_000)
    with d.fast():
        for row in rows.all():
            expect(row).to_contain_text("可用", timeout=180_000)
    d.say("后台自动解析: PDF 按页切分并去掉页眉页码, Excel 每一行转成文字, PPT 连备注和表格一起读取。")
    d.wait(1.5)
    d.say("检索测试可以看到提问时会引用哪些片段, 关键词高亮显示。")
    d.type(p.get_by_label("检索测试问题"), "A级客户的折扣上限是多少")
    d.click(p.get_by_role("button", name="检索"), after=2.5)
    d.say("点资料名称可以预览切分结果, 还能在片段里查找。")
    d.click(p.get_by_role("button", name="差旅费用管理制度", exact=True), after=1.5)
    drawer = p.get_by_role("dialog", name="差旅费用管理制度")
    d.type(drawer.get_by_label("在片段中查找"), "住宿")
    d.wait(2.0)
    d.close_drawer()
    d.say("每份资料可以限定可见范围。比如新品激励政策的培训 PPT, 只让数据建模师看到。")
    d.click(p.get_by_role("button", name="编辑 2026年销售政策培训"), after=0.8)
    dlg = p.get_by_role("dialog", name="编辑资料")
    d.click(dlg.get_by_label("编辑可见范围"), after=0.5)
    d.click(d.option("数据建模师"), after=0.4)
    dlg.get_by_label("编辑可见范围").press("Escape")
    time.sleep(0.4)
    d.click(dlg.get_by_role("button", name="保存"), after=1.5)

    d.say("资料还能反过来补充指标口径: 让大模型从 “销售指标口径手册” 里提取同义词、口径说明和新指标。")
    d.click(p.get_by_role("button", name="提取口径建议 销售指标口径手册"), after=0.5)
    dlg = p.get_by_role("dialog", name="从资料提取口径建议")
    with d.fast():
        expect(dlg.locator(".kb-section, .ant-alert, .ant-result").first).to_be_visible(timeout=180_000)
    d.wait(1.0)
    d.say("每条建议都标出原文出处。比如 “营业收入”、“开票收入” 是 “销售收入” 的同义词。")
    d.scroll(300, pause=1.5)
    d.say("手册里定义了 “回款率”, 但语义模型里还没有, 可以一键新建成指标候选。这里只采纳同义词。")
    for cb in dlg.locator(".kb-def .ant-checkbox-input").all():
        if cb.is_checked():
            cb.uncheck()
    ok = dlg.get_by_role("button", name=re.compile(r"写入工作区 \(\d+\)"))
    if ok.count():
        d.click(ok, after=2.0)
    else:
        d.click(dlg.get_by_role("button", name="关闭"), after=1.0)
    d.say("采纳的内容先进入工作区, 由建模师统一发布后才生效。")
    d.wait(0.5)


def ch_security(d):
    p = d.page
    d.logout()
    d.chapter("第三部分", "数据权限与按资料回答", "每个人只看到自己该看的")
    d.login("zhangwei", "华东销售代表张伟")
    d.say("张伟是业务分析师, 菜单里只有 “智能问数”。问同样的排名问题:")
    turn = d.ask("上个月各大区销售收入排名", read=0.5)
    d.hover(turn.locator(".scope .ant-tag-gold"))
    d.say("他只能看到华东大区。金色的锁定标签表示系统按权限自动加上的条件, 不能移除。")
    d.wait(1.5)
    d.say("问其他大区, 直接拒绝并说明他的数据范围; 追问、改口径都绕不过去。")
    d.ask("上个月华北大区的销售收入", read=2.5)
    d.say("毛利、毛利率属于财务口径, 对销售代表不可见。")
    d.ask("今年的毛利率", read=2.5)

    d.say("制度类问题会从知识库里找答案。问出差住宿标准:")
    turn = d.ask("一线城市出差住宿标准是多少", read=1.5)
    d.say("答案标明 “依据资料回答”, 并给出出处: 差旅费用管理制度第 1 页。展开可以核对原文。")
    src = turn.locator(".doc-sources .ant-collapse-header").first
    if src.count():
        d.click(src, after=2.5)
    d.say("新品激励政策只写在限定给建模师的 PPT 里, 张伟问不到, 内容不会泄露。")
    d.ask("新品上市有什么激励政策", read=2.5)
    d.say("数据里没有的指标, 拒答时会附上资料中的相关内容, 比如回款率的计算口径。")
    d.ask("今年的回款率是多少", read=3.0)


def ch_model(d):
    p = d.page
    d.logout()
    d.chapter("第四部分", "语义模型", "口径统一在这里定义")
    d.login("lisi", "数据建模师李思")
    d.say("建模师负责维护语义模型: 数据集、关系、维度、指标和同义词。")
    d.menu("数据集与关系")
    d.wait(1.5)
    d.say("关系图显示各数据集之间的关联, 右侧会检查结构问题。")
    d.click(p.get_by_text("关系图", exact=True), after=0.5)
    p.wait_for_function("() => { const el = document.querySelector('.rel-canvas'); return el && el.__graph && el.__graph.rendered; }", timeout=30_000)
    d.wait(2.0)
    xy = p.evaluate("""() => { const g = document.querySelector('.rel-canvas').__graph;
        return g.getClientByCanvas(g.getElementPosition('ds.sales_line')); }""")
    d.move(xy[0], xy[1])
    p.mouse.click(xy[0], xy[1])
    d.say("单击一个数据集, 可以看到它引用了谁、被谁引用, 以及每条关系的关联字段。")
    d.wait(2.0)

    d.menu("指标")
    d.say("指标列表: 21 个指标, 按业务名称、标签、负责人管理。打开 “销售收入”:")
    d.type(p.get_by_label("搜索指标"), "销售收入")
    d.click(p.locator("a.metric-link", has_text=re.compile("^销售收入$")), after=1.5)
    d.say("指标定义: 基于哪个数据集、怎么聚合、按哪个时间维度、有哪些过滤条件, 还有口径说明和同义词。")
    d.scroll(420, pause=1.5)
    d.say("保存前可以试算, 按大区分组看看结果是否符合预期。")
    card = p.locator(".preview-card")
    d.click(card.get_by_label("分组维度"), after=0.4)
    p.keyboard.type("大区")
    time.sleep(0.4)
    d.click(d.option("大区"), after=0.4)
    d.click(card.get_by_role("button", name="运行"), after=0.3)
    expect(card.locator(".ant-table-tbody > tr.ant-table-row").first).to_be_visible(timeout=30_000)
    d.show(card)
    d.wait(2.5)
    d.click(p.get_by_role("button", name="返回指标列表"), after=0.8)
    leave = p.get_by_role("dialog", name="放弃未保存的修改?")
    if leave.count():
        d.click(leave.get_by_role("button", name="放弃修改并离开"), after=0.8)

    d.menu("同义词")
    d.say("同义词页: 刚才从资料里采纳的说法已经在这里, 来源标记为 “文档”。")
    d.wait(1.5)
    d.say("“测试链接” 能看出一句话哪些词没被识别。试试 “今年的营业额”:")
    link = p.locator(".link-card")
    d.type(p.get_by_label("测试问句"), "今年的营业额")
    d.click(link.get_by_role("button", name="测试"), after=0.5)
    expect(link.locator(".lk-unknown, .lk-metric").first).to_be_visible(timeout=30_000)
    d.wait(1.5)
    res = link.locator(".residual button", has_text="销售收入").first
    if res.count():
        d.say("“营业额” 没有识别, 旁边推荐了最接近的指标。一键加为 “销售收入” 的同义词。")
        d.click(res, after=0.8)
        dialog = p.get_by_role("dialog", name="新建词条")
        d.click(dialog.get_by_role("button", name="保存"), after=2.5)
        d.say("再测一次, 已经能直接查询销售收入了。")
        d.wait(1.0)

    d.menu("知识图谱")
    d.say("知识图谱把指标、维度、数据集和同义词连在一起, 便于查看影响范围。聚焦到 “销售收入”:")
    d.click(p.get_by_label("聚焦对象"), after=0.3)
    p.keyboard.type("销售收入")
    time.sleep(0.6)
    d.click(d.option("指标 · 销售收入"), after=3.0)

    d.menu("评测")
    d.say("发布前要保证质量。评测页导入 Demo 验收集: 25 个标准问题, 每题都有标准答案 SQL。")
    d.click(p.get_by_role("tab", name="用例"), after=0.5)
    d.click(p.get_by_role("button", name="导入 Demo 验收集"), after=1.5)
    d.click(p.get_by_role("button", name="运行评测"), after=0.8)
    start = p.get_by_role("dialog", name="运行评测")
    d.click(start.get_by_role("button", name=re.compile(r"运行 \d+ 个用例")), after=0.5)
    run = p.locator(".eval-run")
    with d.fast():
        expect(run.locator(".ant-badge-status-text").first).to_have_text(re.compile("全部通过|有失败|出错"), timeout=600_000)
    d.say("每题按真实问数流程运行, 结果与标准答案逐项比对: 25 个全部通过。")
    d.wait(3.0)

    d.menu("版本与发布")
    d.say("现在发布工作区里的改动。先校验, 再生成候选版本并自动跑一遍评测。")
    d.click(p.locator(".changes-banner").get_by_role("button", name="查看并发布"), after=0.5)
    pub = p.get_by_role("dialog", name="发布语义模型")
    with d.fast():
        expect(pub.get_by_text("校验通过")).to_be_visible(timeout=60_000)
    d.wait(1.5)
    d.type(pub.get_by_label("发布说明"), "新增同义词: 营业额、营业收入等")
    d.click(pub.get_by_role("button", name=re.compile(r"下一步: 评测 \d+ 个用例")), after=0.5)
    with d.fast():
        expect(pub.locator(".pre-eval-stats")).to_be_visible(timeout=600_000)
    d.say("候选版本评测全部通过, 可以放心激活。")
    d.wait(2.0)
    label = re.search(r"候选版本 (\S+) 已生成", pub.locator(".pre-eval").inner_text()).group(1)
    d.click(pub.get_by_role("button", name=f"激活 {label}"), after=2.0)
    d.say("每个版本都是不可变快照, 可以和任意版本对比差异, 出问题时一键回滚。")
    d.click(p.get_by_role("button", name=f"对比 {label}"), after=2.5)
    d.wait(1.5)
    d.close_drawer()


def ch_sources(d):
    p = d.page
    d.logout()
    d.chapter("第五部分", "数据接入", "连上企业已有的数据库")
    d.login("admin", "管理员")
    d.menu("数据源")
    d.say("数据源页管理接入的数据库, 目前是 ERP (PostgreSQL) 和 MES (MySQL)。新建数据源有向导:")
    d.click(p.get_by_role("button", name="新建数据源"), after=0.8)
    wiz = p.get_by_role("dialog", name="新建数据源")
    d.say("填写连接信息, 先测试连通性和是否为只读账号; 密码加密保存, 保存后自动扫描表结构。")
    d.wait(3.0)
    d.click(wiz.get_by_role("button", name="取消").first if wiz.get_by_role("button", name="取消").count() else p.locator(".ant-modal-close").first, after=0.8)
    d.say("打开 ERP 数据源, 扫描表结构。扫描在后台进行, 可以离开页面。")
    d.click(p.locator("tr.ant-table-row").first, after=1.0)
    scan = p.get_by_role("button", name=re.compile("扫描表结构|重新扫描")).first
    d.click(scan, after=0.5)
    confirm = p.locator(".ant-popconfirm").get_by_role("button", name="扫描")
    if confirm.count():
        d.click(confirm, after=0.5)
    tables = p.locator(".ds-tables tr.ant-table-row")
    with d.fast():
        expect(tables.first).to_be_visible(timeout=120_000)
    d.say("扫描到全部表与字段, 已经被语义模型用到的表会标出来。")
    d.wait(1.5)
    d.type(p.get_by_label("搜索表"), "sales_order_line")
    d.click(p.locator(".ds-tables tr.ant-table-row", has_text="sales_order_line").first, after=1.2)
    d.say("字段列表里自动识别出外键, 样例数据页只读地取前 20 行预览。")
    d.wait(1.5)
    d.click(p.get_by_role("tab", name="样例数据"), after=2.5)
    d.say("对于新数据源, 勾选表就能自动生成数据集、维度和关系的草稿, 建模师再补充指标。")
    d.wait(1.0)


def ch_admin(d):
    p = d.page
    d.chapter("第六部分", "运营、权限与审计", "看得见、管得住、可追溯")
    d.menu("问数运营")
    d.say("问数运营页汇总失败、拒答、需要澄清和差评的问题, 帮助持续改进语义模型。")
    d.wait(1.5)
    q = p.locator("a.run-q").first
    d.click(q, after=1.2)
    trace = p.get_by_role("dialog", name="问答追溯")
    d.say("点开任一问题就是完整的问答追溯: 回答、口径、SQL、理解过程与耗时, 以及相关审计记录。")
    d.wait(1.0)
    d.click(trace.get_by_role("tab", name=re.compile("审计")), after=2.5)
    d.close_drawer()

    d.menu("用户与角色")
    d.say("用户与角色: 功能权限按角色分配; 用户属性 (比如负责的大区) 供数据权限引用。")
    d.wait(3.0)
    d.menu("数据权限")
    d.say("数据权限分三层: 行级策略按大区隔离, 指标授权禁止销售看财务口径, 列级策略可以对客户名称等字段脱敏。")
    d.scroll(500, pause=2.0)
    d.say("还可以模拟任意用户: 以张伟身份模拟一个问题, 看系统会怎样审批、注入哪些条件。")
    card = p.locator(".sim-card")
    d.show(card)
    d.click(card.get_by_label("模拟用户"), after=0.4)
    d.click(d.option("张伟"), after=0.4)
    d.type(card.get_by_label("模拟问题"), "上个月各大区销售收入")
    d.click(card.get_by_role("button", name="模拟"), after=0.5)
    with d.fast():
        expect(card.locator(".sim-result .ant-alert")).to_be_visible(timeout=60_000)
    d.wait(3.0)

    d.menu("审计日志")
    d.say("审计日志记录每一次登录、提问、审批、执行的 SQL、配置变更和发布, 不可修改。")
    d.wait(2.0)
    d.click(p.get_by_text("时间线", exact=True), after=2.5)
    d.say("时间线视图按天汇总, 谁在什么时候做了什么一目了然。")
    d.wait(1.5)


def outro(d):
    d.card("""<div class="wrap"><div class="brand"><div class="logo">问</div>红创智能问数</div>
      <h1>一句话, 查准数</h1><div class="sub">语义模型统一口径 · 大模型理解问题 · 知识库补充制度 · 权限与审计全程可控</div>
      <div class="pts"><span class="pt">结论先行</span><span class="pt">口径随行</span><span class="pt">可以追溯</span>
      <span class="pt">按权限可见</span><span class="pt">发布前自动评测</span></div>
      <div class="foot">谢谢观看</div></div>""")
    d.say("红创智能问数: 一句话查准数。语义模型统一口径, 大模型理解问题, 知识库补充制度, 权限与审计全程可控。", hold=6.0)
    d.say("谢谢观看。", hold=3.0)
    d._close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--out", default="/tmp/demo-video")
    ap.add_argument("--password", default="demo123")
    ap.add_argument("--only", default=None, help="调试: 只跑某些分镜, 逗号分隔 (ask,kb,security,model,sources,admin)")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    vid_dir = os.path.join(a.out, "video")
    shutil.rmtree(vid_dir, ignore_errors=True)
    scenes = [("intro", intro), ("ask", ch_ask), ("kb", ch_kb), ("security", ch_security), ("model", ch_model),
              ("sources", ch_sources), ("admin", ch_admin), ("outro", outro)]
    only = set(a.only.split(",")) if a.only else None
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": W, "height": H}, locale="zh-CN", device_scale_factor=1,
                                  record_video_dir=vid_dir, record_video_size={"width": W, "height": H})
        ctx.add_init_script(CURSOR_JS)
        page = ctx.new_page()
        d = Demo(page, a.base, a.password, a.out)
        failed = []
        if only and "ask" not in only:                  # 调试单个分镜: 先以管理员登录
            page.goto(a.base + "/")
            d.login("admin", "管理员")
        for name, fn in scenes:
            if only and name not in only:
                continue
            t = d.now()
            d.scene = name
            try:
                fn(d)
                d._p(f"== {name} 完成 ({d.now() - t:.0f} 秒)")
            except Exception as e:  # noqa: BLE001
                failed.append(name)
                d._p(f"!! {name} 出错: {str(e).splitlines()[0][:300]}")
                page.screenshot(path=os.path.join(a.out, f"error-{name}.png"))
        d._close()
        video = page.video
        ctx.close()
        src = video.path()
        shutil.move(src, os.path.join(a.out, "raw.webm"))
        browser.close()
    with open(os.path.join(a.out, "cues.json"), "w") as f:
        json.dump(d.cues, f, ensure_ascii=False, indent=1)
    d._p(f"录制完成: {d.now():.0f} 秒, 字幕 {len(d.cues)} 条; 出错的分镜: {failed or '无'}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
