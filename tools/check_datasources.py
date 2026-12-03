#!/usr/bin/env python3
"""声明在 demo/semantic_model.json 里的数据源是否真能连通并采集 —— 逐个 测试连接 → 同步扫描。

    python3 tools/check_datasources.py                                  # 全部数据源
    python3 tools/check_datasources.py --base http://localhost:3100 --only eam,wms,srm,trace,hr
    python3 tools/check_datasources.py --skip-scan                      # 只测连通, 不采集

指标1 的证据: 每个类型都走同一条 UI 背后的 API 路径 (配置解析在 AI Plane, 密码从元数据库解密)。
达梦 (lims) 在本机 macOS 装不上 dmPython, 属已知限制 (docs/acceptance/indicator1-sources.md),
默认不算失败; 用 --strict 把它也算进退出码。
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from e2e_metric_flow import api  # noqa: E402

KNOWN_LIMITS = {"lims": "达梦驱动 dmPython 在本机 macOS 装不上"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--only", help="逗号分隔的数据源编码, 默认全部")
    ap.add_argument("--skip-scan", action="store_true", help="只做测试连接, 不扫描表结构")
    ap.add_argument("--strict", action="store_true", help="已知限制 (达梦驱动) 也算失败")
    args = ap.parse_args()

    call = api(args.base, "admin")
    want = set(args.only.split(",")) if args.only else None
    items = [d for d in call("GET", "/datasources")[1]["items"] if not want or d["code"] in want]
    if want:
        missing = want - {d["code"] for d in items}
        if missing:
            print("数据源不存在:", ", ".join(sorted(missing)))
            return 1

    bad = []
    known = []
    for d in items:
        t = call("POST", f"/datasources/{d['id']}/test")[1] or {}
        pw = "密码已加密" if d["has_password"] else "无密码"
        if t.get("ok"):
            line = (f"✓ {d['code']:<6} {d['type']:<11} {pw:<10} {t['version'][:38]:<38} "
                    f"{t['latency_ms']} ms"
                    + (" · 只读已核验" if t.get("readonly") else f" · {t.get('readonly_detail')}"))
            if not args.skip_scan:
                s = call("POST", f"/datasources/{d['id']}/introspect?wait=true")[1] or {}
                sm = s.get("summary") or {}
                if sm.get("tables"):
                    line += f" · 扫描 {sm['tables']} 表 / {sm['columns']} 字段"
                    if sm.get("profile_errors"):
                        line += f" ({len(sm['profile_errors'])} 张表取样失败)"
                else:
                    line = f"✗ {d['code']:<6} {d['type']:<11} 扫描失败: {(s.get('error') or s)[:160]}"
                    bad.append(d["code"])
        else:
            line = f"✗ {d['code']:<6} {d['type']:<11} {pw:<10} {(t.get('error') or '未知错误')[:120]}"
            if not args.strict and d["code"] in KNOWN_LIMITS:
                line += f"  [已知限制: {KNOWN_LIMITS[d['code']]}]"
                known.append(d["code"])
            else:
                bad.append(d["code"])
        print(line)

    passed = len(items) - len(bad) - len(known)
    tail = f"; 失败: {', '.join(bad)}" if bad else ""
    if known:
        tail += f"; 已知限制: {', '.join(known)}"
    print(f"\n通过 {passed}/{len(items)}" + tail)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
