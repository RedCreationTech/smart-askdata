#!/usr/bin/env python3
"""部署后的接口冒烟测试 (只用标准库, 不需要浏览器)。从任意能访问服务器的机器运行:
    python3 tools/deploy/smoke.py http://<服务器>:3300 <账号文件> [--kb demo/kb]
账号文件每行 “用户名 密码 …” (即服务器上的 config/accounts.txt)。
检查: 登录与旧密码失效、行级权限、财务口径、MES (MariaDB)、越权 403, 以及 (--kb 时) 上传 Demo 资料后按资料回答。
"""
import argparse
import base64
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request


class Client:
    def __init__(self, base, user=None, password=None):
        self.base = base.rstrip("/")
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        if user:
            s, _ = self.call("POST", "/auth/login", {"username": user, "password": password})
            if s != 200:
                raise RuntimeError("%s 登录失败: HTTP %s" % (user, s))

    def call(self, method, path, body=None, raw=False, timeout=180):
        req = urllib.request.Request(self.base + "/api/v1" + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with self.op.open(req, timeout=timeout) as r:
                t = r.read().decode()
                return r.status, (t if raw else (json.loads(t) if t else None))
        except urllib.error.HTTPError as e:
            return e.code, None

    def ask(self, q):
        t_conv = time.time()
        _, c = self.call("POST", "/conversations", {})
        conv_seconds = time.time() - t_conv
        t0 = time.time()
        s, text = self.call("POST", "/conversations/%s/ask" % c["id"], {"question": q}, raw=True)
        evs = {}
        for block in (text or "").split("\n\n"):
            ev = [l[6:].strip() for l in block.splitlines() if l.startswith("event:")]
            data = "\n".join(l[5:].strip() for l in block.splitlines() if l.startswith("data:"))
            if ev:
                try:
                    evs.setdefault(ev[0], []).append(json.loads(data) if data else None)
                except ValueError:
                    pass
        answer = (evs.get("answer") or [{}])[-1] or {}
        result = (evs.get("result") or [None])[-1]
        return {"http": s, "seconds": round(time.time() - t0, 1), "conv_seconds": round(conv_seconds, 2), "answer": answer, "result": result,
                "clarify": (evs.get("clarify") or [None])[-1]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("accounts")
    ap.add_argument("--kb", default=None, help="Demo 资料目录 (demo/kb); 给出时以 lisi 身份上传并验证按资料回答")
    ap.add_argument("--llm", action="store_true", help="服务器已配置大模型时, 验证整理式回答、日常说法理解与提取口径建议 (需要已有 Demo 资料)")
    a = ap.parse_args()
    pw = {}
    for line in open(a.accounts, encoding="utf-8"):
        p = line.split()
        if len(p) >= 2 and not line.startswith("#"):
            pw[p[0]] = p[1]
    results = []

    def check(name, ok, detail):
        results.append(ok)
        print("%s %s — %s" % ("✓" if ok else "✗", name, detail), flush=True)

    with urllib.request.urlopen(a.base.rstrip("/") + "/api/health", timeout=30) as r:
        check("健康检查", r.status == 200, "HTTP %s" % r.status)
    s, _ = Client(a.base).call("POST", "/auth/login", {"username": "admin", "password": "demo123"})
    check("Demo 旧密码已失效", s == 401, "admin/demo123 → HTTP %s" % s)
    s, _ = Client(a.base).call("GET", "/admin/audit")
    check("未登录调用接口", s == 401, "审计日志 → HTTP %s" % s)
    users = {u: Client(a.base, u, pw[u]) for u in ["admin", "lisi", "zhangwei", "qa_wang"]}
    check("四个账号用新密码登录", True, "、".join(users))

    r = users["admin"].ask("上个月各大区销售收入排名")
    rows = (r["result"] or {}).get("rows") or []
    check("管理员: 各大区排名", len(rows) == 5, "%d 行, %s 秒 · %s" % (len(rows), r["seconds"], r["answer"].get("text", "")[:40]))
    r = users["zhangwei"].ask("上个月各大区销售收入排名")
    rows = (r["result"] or {}).get("rows") or []
    check("张伟: 行级权限只剩华东", len(rows) == 1 and "华东" in json.dumps(rows, ensure_ascii=False), "%d 行 %s" % (len(rows), rows[:1]))
    r = users["zhangwei"].ask("今年的毛利率")
    rej = r["answer"].get("reject") or {}
    check("张伟: 财务口径被拒", rej.get("reason") == "policy_denied", r["answer"].get("text", "")[:40])
    s, _ = users["zhangwei"].call("GET", "/admin/users")
    check("张伟: 用户管理接口", s == 403, "HTTP %s" % s)
    r = users["qa_wang"].ask("上个月的批次放行率是多少?")
    check("王质量: 批次放行率 (MariaDB)", "97.73" in r["answer"].get("text", ""), "%s · %s 秒" % (r["answer"].get("text", "")[:40], r["seconds"]))
    r = users["qa_wang"].ask("列出上个月被拒收的批次")
    rows = (r["result"] or {}).get("rows") or []
    check("王质量: 拒收批次明细", len(rows) == 2, "%d 行" % len(rows))

    if a.kb:
        have = {d["title"] for d in (users["lisi"].call("GET", "/kb/documents")[1] or {}).get("items", [])}
        up = 0
        for name in sorted(os.listdir(a.kb)):
            if name.rsplit(".", 1)[-1] not in ("docx", "pdf", "xlsx", "pptx") or name.rsplit(".", 1)[0] in have:
                continue
            data = base64.b64encode(open(os.path.join(a.kb, name), "rb").read()).decode()
            s, d = users["lisi"].call("POST", "/kb/documents?wait=true", {"file_name": name, "content_base64": data})
            up += 1 if s in (200, 201, 202) else 0
        docs = (users["lisi"].call("GET", "/kb/documents")[1] or {}).get("items", [])
        check("李思: 上传 Demo 资料", all(d.get("status") == "indexed" for d in docs) and len(docs) >= 4,
              "本次上传 %d 份; 状态 %s" % (up, "、".join("%s:%s" % (d["title"][:6], d.get("status")) for d in docs)))
        s, hits = users["lisi"].call("POST", "/kb/search", {"query": "A级客户的折扣上限是多少"})
        first = ((hits or {}).get("hits") or [{}])[0]
        check("知识库检索 (向量 + 关键词)", (hits or {}).get("mode") == "hybrid" and "折扣上限" in first.get("content", ""),
              "模式 %s; 首条: %s" % ((hits or {}).get("mode"), first.get("content", "")[:30]))
        r = users["zhangwei"].ask("一线城市出差住宿标准是多少")
        doc = r["answer"].get("doc") or {}
        check("张伟: 按资料回答", bool(doc) and "600" in r["answer"].get("text", ""), "%s · %s 秒" % (r["answer"].get("text", "")[:50], r["seconds"]))

    if a.llm:
        r = users["zhangwei"].ask("一线城市出差住宿标准是多少")
        doc = r["answer"].get("doc") or {}
        check("大模型: 按资料整理回答", doc.get("mode") == "llm" and "600" in r["answer"].get("text", ""),
              "模式 %s · %s 秒 · %s" % (doc.get("mode"), r["seconds"], r["answer"].get("text", "")[:50]))
        r = users["qa_wang"].ask("今年退货原因分布")
        opts = [o.get("label") for o in ((r["clarify"] or {}).get("options") or [])]
        rows = (r["result"] or {}).get("rows") or []
        check("大模型: 理解日常说法", any("退货金额" in (o or "") for o in opts) or bool(rows),
              "%s · %s 秒" % (("先确认: " + "、".join(opts)) if opts else ("%d 行" % len(rows)) if rows else r["answer"].get("text", "")[:40], r["seconds"]))
        docs = (users["lisi"].call("GET", "/kb/documents")[1] or {}).get("items", [])
        manual = [d["id"] for d in docs if "口径手册" in d["title"]]
        if manual:
            t0 = time.time()
            s, sug = users["lisi"].call("POST", "/kb/suggestions", {"document_ids": manual[:1]}, timeout=300)
            items = (sug or {}).get("items") or []
            syn = [i.get("text") for i in items if i.get("type") == "synonym"]
            check("大模型: 从资料提取口径建议", s == 200 and len(syn) > 0,
                  "HTTP %s · %.0f 秒 · 同义词 %s; 共 %d 条建议" % (s, time.time() - t0, "、".join(x for x in syn if x)[:40], len(items)))
        else:
            check("大模型: 从资料提取口径建议", False, "没有找到 “销售指标口径手册”, 先用 --kb 上传 Demo 资料")

    n = len(results)
    print("\n%d/%d 项通过" % (sum(results), n))
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
