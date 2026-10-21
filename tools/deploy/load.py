#!/usr/bin/env python3
"""简单并发压测 (只用标准库): N 个并发会话, 每个会话依次问一组问题, 统计耗时与错误。
    python3 tools/deploy/load.py http://<服务器>:3300 <账号文件> [--sessions 20] [--rounds 5]"""
import argparse
import os
import statistics
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke  # noqa: E402

QUESTIONS = {
    "admin": ["上个月各大区销售收入排名", "今年各产品线的毛利率", "今年每个月的销售收入趋势"],
    "zhangwei": ["上个月各大区销售收入排名", "今年华东大区的销售收入", "一线城市出差住宿标准是多少"],
    "qa_wang": ["上个月的批次放行率是多少?", "今年各产线的产量和收率", "列出上个月被拒收的批次"],
    "lisi": ["上季度退货率最高的5个客户", "近三个月各大区的单均金额", "今年以来销售收入最高的5个产品"],
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("accounts")
    ap.add_argument("--sessions", type=int, default=20)
    ap.add_argument("--rounds", type=int, default=5)
    a = ap.parse_args()
    pw = {l.split()[0]: l.split()[1] for l in open(a.accounts, encoding="utf-8") if not l.startswith("#") and len(l.split()) >= 2}
    users = list(QUESTIONS)
    clients = []
    for i in range(a.sessions):
        u = users[i % len(users)]
        clients.append((u, smoke.Client(a.base, u, pw[u])))
        time.sleep(0.2)
    lat, conv, errors, lock = [], [], [], threading.Lock()

    def worker(u, c):
        qs = QUESTIONS[u]
        for i in range(a.rounds):
            q = qs[i % len(qs)]
            try:
                r = c.ask(q)
                ok = r["http"] == 200 and (r["answer"].get("text") or r["clarify"])
                with lock:
                    (lat if ok else errors).append(r["seconds"] if ok else (u, q, r["http"]))
                    conv.append(r["conv_seconds"])
            except Exception as e:  # noqa: BLE001
                with lock:
                    errors.append((u, q, str(e)[:80]))

    t0 = time.time()
    ts = [threading.Thread(target=worker, args=uc) for uc in clients]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    wall = time.time() - t0
    lat.sort()
    p = lambda q: lat[min(len(lat) - 1, int(len(lat) * q))]  # noqa: E731
    print("并发会话 %d, 共 %d 次问数, 用时 %.1f 秒 (%.1f 次/秒)" % (a.sessions, len(lat) + len(errors), wall, (len(lat) + len(errors)) / wall))
    if lat:
        print("成功 %d: 中位数 %.2f 秒, P95 %.2f 秒, 最慢 %.2f 秒" % (len(lat), statistics.median(lat), p(0.95), lat[-1]))
    if conv:
        conv.sort()
        print("新建对话: 中位数 %.2f 秒, 最慢 %.2f 秒" % (statistics.median(conv), conv[-1]))
    print("失败 %d%s" % (len(errors), (": %s" % errors[:5]) if errors else ""))
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
