"""问数页「提问必须有回音」回归脚本。

背景: 用户报告点建议按钮 / 点发送都没反应, 输入框里的字还会消失。根因是前端把后端的失败
全部吞掉了 (:http 没有 on-err 就丢弃错误、提问建会话的 POST 没有错误出口、输入框在请求成功
前就被清空), 于是任何后端拒绝都表现为「点了没反应」。

本脚本覆盖:
  A1 登录后进入问数页, 建议按钮可见
  A2 点建议按钮 → 请求真的到了后端 (POST /conversations 201 + POST .../ask 200), 卡片出现
  A3 打字 + 点发送 → POST .../ask 200, 输入框清空, 卡片出现
  A4 提问发不出去 (网络中断) → 卡片上写明失败原因, 输入框里的字还在, 有提示
  A5 会话失效 (cookie 被改坏) → 回到登录页并提示, 重新登录后问题仍在输入框里

运行: python3 tools/e2e_ask_flow.py --base http://localhost:3100 --out /tmp/e2e-ask
输出: <out>/results.json 与 <out>/shots/*.png
"""
import argparse
import json
import os
import re
import sys
import time
from contextlib import contextmanager
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

PASSWORDS = {"admin": "demo123"}


def clean_err(e):
    s = str(e).split("Call log:")[0].strip()
    lines = [x.strip() for x in s.splitlines() if x.strip()]
    return " / ".join(lines[:4])[:500]


class Recorder:
    def __init__(self, base, out):
        self.base, self.out = base, out
        self.steps = []
        self.started = time.strftime("%Y-%m-%d %H:%M:%S")
        os.makedirs(os.path.join(out, "shots"), exist_ok=True)

    @contextmanager
    def step(self, code, title, expected, page):
        rec = {"code": code, "title": title, "expected": expected, "status": "pass",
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
                except Exception:  # noqa: BLE001
                    pass
        rec["seconds"] = round(time.time() - t0, 1)
        self.steps.append(rec)
        mark = {"pass": "✓", "fail": "✗", "warn": "!"}.get(rec["status"], "·")
        print(f"{mark} {code} {title} — {rec['actual'] or rec.get('error', '')}", flush=True)
        self.save()

    def shot(self, target, rec, suffix=""):
        name = f"{rec['code']}{'-' + suffix if suffix else ''}.png"
        target.screenshot(path=os.path.join(self.out, "shots", name))
        rec.setdefault("shots", []).append(f"shots/{name}")
        rec["shot"] = f"shots/{name}"

    def save(self):
        with open(os.path.join(self.out, "results.json"), "w") as f:
            json.dump({"base": self.base, "started": self.started,
                       "finished": time.strftime("%Y-%m-%d %H:%M:%S"), "steps": self.steps},
                      f, ensure_ascii=False, indent=1)


def login_form(page, user="admin"):
    """在当前页面的登录表单上登录 (不刷新页面, 这样 db 里的草稿还在)。"""
    page.get_by_label("用户名").fill(user)
    page.get_by_label("密码").fill(PASSWORDS.get(user, "demo123"))
    page.get_by_role("button", name="登录").click()
    expect(page.get_by_label("输入问题")).to_be_visible(timeout=20_000)


def login(page, base, user="admin"):
    page.goto(base + "/")
    login_form(page, user)


def watch_toasts(page):
    """记录页面上出现过的所有提示 (antd message 会自动消失, 断言要靠这份记录)。"""
    page.evaluate(
        """() => {
          window.__toasts = [];
          const grab = () => document.querySelectorAll('.ant-notification-notice').forEach(n => {
            const t = (n.innerText || '').replace(/\\s+/g, ' ').trim();
            if (t && !window.__toasts.includes(t)) window.__toasts.push(t);
          });
          new MutationObserver(grab).observe(document.documentElement, {childList: true, subtree: true});
        }"""
    )


def toasts(page):
    return page.evaluate("() => window.__toasts || []")


def reset_toasts(page):
    page.evaluate("() => { window.__toasts = []; "
                  "document.querySelectorAll('.ant-notification-notice').forEach(n => n.remove()); }")


def new_conversation(page):
    page.get_by_role("button", name="新对话").click()
    expect(page.locator(".turn")).to_have_count(0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3100")
    ap.add_argument("--out", default="/tmp/e2e-ask")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    R = Recorder(args.base, args.out)
    base = args.base

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
        page = ctx.new_page()
        calls = []
        page.on("response", lambda r: calls.append((r.request.method, r.url.replace(base, ""), r.status))
                if "/api/v1/" in r.url else None)

        with R.step("A1", "登录后进入问数页", "问数输入框与 6 个建议按钮可见", page) as s:
            login(page, base)
            expect(page.get_by_label("输入问题")).to_be_visible()
            watch_toasts(page)
            sugg = page.locator(".suggestions button")
            expect(sugg).to_have_count(6)
            s["actual"] = f"输入框可见, 建议按钮 {sugg.count()} 个"
            R.shot(page, s)

        with R.step("A2", "点建议按钮: 请求真的发到后端", "POST /conversations 201 且 POST .../ask 200, 卡片出现", page) as s:
            calls.clear()
            q = "上个月各大区销售收入排名"
            with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/ask"),
                                      timeout=120_000) as sse:
                page.locator(".suggestions button").first.click()
                expect(page.locator(".turn")).to_have_count(1, timeout=20_000)
            expect(page.locator(".turn .question").first).to_have_text(q)
            expect(page.locator(".turn").first.locator(".card-foot, .answer-card.ant-alert, .options")).to_be_visible(timeout=180_000)
            posted = [c for c in calls if c[0] == "POST"]
            s["data"]["calls"] = posted
            s["data"]["sse_status"] = sse.value.status
            s["actual"] = "; ".join(f"{m} {u.split('?')[0]} {st}" for m, u, st in posted)
            R.shot(page, s)
            assert any(u.endswith("/conversations") and st == 201 for _, u, st in posted), s["actual"]
            assert sse.value.status == 200, s["actual"]

        with R.step("A3", "打字 + 点发送: 提问真的发出去了", "POST .../ask 200, 输入框清空, 卡片出现", page) as s:
            calls.clear()
            q = "今年每个月的销售收入趋势"
            before = page.locator(".turn").count()
            page.get_by_label("输入问题").fill(q)
            with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/ask"),
                                      timeout=120_000) as sse:
                page.get_by_role("button", name="发送").click()
                expect(page.locator(".turn")).to_have_count(before + 1, timeout=20_000)
            expect(page.locator(".turn .question").nth(before)).to_have_text(q)
            expect(page.locator(".turn").nth(before).locator(".card-foot, .answer-card.ant-alert, .options")).to_be_visible(timeout=180_000)
            sent = page.get_by_label("输入问题").input_value()
            posted = [c for c in calls if c[0] == "POST"]
            s["data"]["calls"] = posted
            s["data"]["input_after"] = sent
            s["actual"] = "; ".join(f"{m} {u.split('?')[0]} {st}" for m, u, st in posted) + f"; 发送后输入框: {sent!r}"
            R.shot(page, s)
            assert sse.value.status == 200, s["actual"]
            assert sent == "", f"发送成功后输入框没清空: {sent!r}"

        with R.step("A4", "提问发不出去: 失败必须看得见", "卡片上写明失败原因, 输入框里的文字不丢, 有提示", page) as s:
            new_conversation(page)
            page.route("**/api/v1/conversations", lambda route: route.abort("failed"))
            q = "这句话不该被吞掉"
            page.get_by_label("输入问题").fill(q)
            page.get_by_role("button", name="发送").click()
            expect(page.locator(".turn")).to_have_count(1, timeout=20_000)
            alert = page.locator(".turn .answer-card.ant-alert")
            expect(alert).to_be_visible(timeout=20_000)
            err_text = alert.inner_text()
            kept = page.get_by_label("输入问题").input_value()
            toast = page.locator(".ant-notification-notice")
            toast_text = toast.first.inner_text() if toast.count() else ""
            s["data"] = {"error_card": re.sub(r"\s+", " ", err_text).strip()[:200],
                         "toast": re.sub(r"\s+", " ", toast_text).strip()[:200],
                         "input_after": kept}
            s["actual"] = f"卡片: {s['data']['error_card'][:80]}; 提示: {s['data']['toast'][:60]}; 输入框保留: {kept!r}"
            R.shot(page, s)
            assert "这次没能完成查询" in err_text, s["actual"]
            assert kept == q, f"输入框内容被清空了: {kept!r}"

        with R.step("A5", "会话失效: 回登录页并保留问题", "401 后回到登录页并提示, 重新登录后问题仍在输入框", page) as s:
            page.unroute("**/api/v1/conversations")
            reset_toasts(page)
            # 把会话 cookie 改坏 → 之后所有请求都是 401 (等价于服务端会话失效)
            ctx.add_cookies([{"name": "hongchuang.askdata", "value": "broken-session",
                              "domain": urlparse(base).hostname, "path": "/"}])
            new_conversation(page)
            q = "会话失效也要看得见"
            page.get_by_label("输入问题").fill(q)
            page.get_by_role("button", name="发送").click()
            expect(page.get_by_role("button", name="登录")).to_be_visible(timeout=20_000)
            seen = toasts(page)
            s["data"]["toasts"] = seen
            s["actual"] = "回到登录页; 提示: " + " | ".join(seen)
            R.shot(page, s)
            assert any("登录已失效" in t for t in seen), s["actual"]
            # 重新登录 (不刷新页面): 问题仍在输入框里, 可以直接再发一次
            login_form(page)
            kept = page.get_by_label("输入问题").input_value()
            s["data"]["input_after_relogin"] = kept
            s["actual"] += f"; 重新登录后输入框: {kept!r}"
            R.shot(page, s, "relogin")
            assert kept == q, f"重新登录后问题丢了: {kept!r}"

        ctx.close()
        browser.close()
    R.save()
    n = len(R.steps)
    bad = [s for s in R.steps if s["status"] == "fail"]
    print(f"\n{n - len(bad)}/{n} 步通过; 结果: {args.out}/results.json")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
