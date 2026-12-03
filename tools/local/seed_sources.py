"""幂等登记数据源靶实例 (验收平台的初始化步骤, 由 tools/local/up.sh 调用)。

前置: zz-test 容器已起、demo/generate_sources.py 已灌数、Core 已就绪且 demo 账号已 seed。
行为: 按 code 查询 → 缺失才创建 → 逐个测试连接 → 表数为 0 时做一次元数据扫描。
口令只随创建请求发给 Core (落库前加密), 本脚本不打印、不落盘。

    services/ai/.venv/bin/python tools/local/seed_sources.py
    services/ai/.venv/bin/python tools/local/seed_sources.py --check   # 只测已有, 不建不扫
    services/ai/.venv/bin/python tools/local/seed_sources.py --no-scan
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
RUN = os.path.join(ROOT, "tools", "local", ".run")

ZZ_PW = os.environ.get("ZZ_PASSWORD", "zztest1234")


def specs():
    def env_int(name, default):
        return int(os.environ.get(name, default))

    return {
        "eam": {
            "name": "设备与能源台账 (PostgreSQL)", "type": "postgresql",
            "conn": {"host": "127.0.0.1", "port": env_int("ZZ_PG_PORT", 15432),
                     "database": os.environ.get("ZZ_DB", "zz"), "user": os.environ.get("ZZ_DB", "zz")},
            "password": ZZ_PW,
        },
        "wms": {
            "name": "仓储物流 (MySQL)", "type": "mysql",
            "conn": {"host": "127.0.0.1", "port": env_int("ZZ_MYSQL_PORT", 13306),
                     "database": os.environ.get("ZZ_DB", "zz"), "user": "root"},
            "password": ZZ_PW,
        },
        "trace": {
            "name": "质量追溯图谱 (同源演示实例)", "type": "neo4j",
            "conn": {"host": "127.0.0.1", "port": env_int("ZZ_NEO4J_PORT", 17687), "user": "neo4j"},
            "password": ZZ_PW,
        },
        "lims": {
            "name": "检验实验室 (达梦 DM8)", "type": "dameng",
            "conn": {"host": "127.0.0.1", "port": env_int("ZZ_DM_PORT", 15236),
                     "database": "SYSDBA", "user": "askdata_ro"},
            "password": os.environ.get("ZZ_DM_RO_PASSWORD", "askdata_ro"),
        },
        "lims_ddl": {
            "name": "检验实验室·建表账号 (达梦)", "type": "dameng",
            "conn": {"host": "127.0.0.1", "port": env_int("ZZ_DM_PORT", 15236),
                     "database": "SYSDBA", "user": "SYSDBA"},
            "password": ZZ_PW,
        },
        "srm": {
            "name": "供应商与来料 (金仓 KingbaseES)", "type": "kingbase",
            "conn": {"host": "127.0.0.1", "port": env_int("ZZ_KES_PORT", 25432),
                     "database": os.environ.get("ZZ_DB", "zz"), "user": "SYSTEM"},
            "password": os.environ.get("ZZ_KES_PASSWORD", ZZ_PW),
        },
    }


def client(base, user, password):
    jar = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def call(method, path, body=None, timeout=300):
        req = urllib.request.Request(
            base.rstrip("/") + "/api/v1" + path,
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json"} if body is not None else {},
        )
        try:
            with opener.open(req, timeout=timeout) as response:
                raw = response.read().decode()
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            raw = error.read().decode()
            try:
                return error.code, json.loads(raw) if raw else None
            except ValueError:
                return error.code, {"raw": raw[:400]}

    deadline = time.monotonic() + 60
    while True:
        status, result = call("POST", "/auth/login", {"username": user, "password": password})
        if status == 200:
            break
        if time.monotonic() > deadline:
            raise SystemExit(f"Core 登录失败 ({status}): {result}")
        time.sleep(2)
    return call


def config_mismatch(source, spec):
    """核对类型及目标连接身份，不能把高权限账号误当作只读验收账号。"""
    conn = source.get("conn") or {}
    mismatch = [key for key in ("host", "port", "database", "user")
                if conn.get(key) != spec["conn"].get(key)]
    if source.get("type") != spec["type"]:
        mismatch.append("type")
    return mismatch


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=f"http://127.0.0.1:{os.environ.get('CORE_PORT', '3000')}")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="demo123")
    ap.add_argument("--check", action="store_true", help="只测试已有数据源, 不创建不扫描")
    ap.add_argument("--no-scan", action="store_true")
    ap.add_argument("--out", default=os.path.join(RUN, "seed-sources.json"))
    args = ap.parse_args()

    call = client(args.base, args.user, args.password)
    wanted = specs()
    status, listed = call("GET", "/datasources")
    if status != 200:
        raise SystemExit(f"读取数据源失败 ({status}): {listed}")
    have = {d["code"]: d for d in listed.get("items", [])}

    created, tests, scans, failures = [], {}, {}, []
    for code, spec in wanted.items():
        ds = have.get(code)
        if ds is None:
            if args.check:
                failures.append(f"{code}: 未登记")
                print(f"FAIL {code:<8} 未登记")
                continue
            st, body = call("POST", "/datasources", {"code": code, **spec})
            if st != 201:
                failures.append(f"{code}: 创建失败 HTTP {st}")
                print(f"FAIL {code:<8} 创建失败 HTTP {st}: {json.dumps(body, ensure_ascii=False)[:200]}")
                continue
            ds = body
            created.append(code)
        mismatch = config_mismatch(ds, spec)
        if mismatch:
            failures.append(f"{code}: 保存的类型或连接配置与预期不一致")
            print(f"FAIL {code:<8} 保存的类型或连接配置与预期不一致 (字段: {', '.join(mismatch)})")
            continue
        st, t = call("POST", f"/datasources/{ds['id']}/test")
        ok = st == 200 and bool((t or {}).get("ok"))
        tests[code] = {"ok": ok, "latency_ms": (t or {}).get("latency_ms"),
                       "readonly": (t or {}).get("readonly"), "version": (t or {}).get("version")}
        print(f"{'PASS' if ok else 'FAIL'} {code:<8} HTTP {st} "
              f"latency={tests[code]['latency_ms']} readonly={tests[code]['readonly']}")
        if not ok:
            failures.append(f"{code}: 连接测试失败")
            continue
        if args.check or args.no_scan:
            continue
        current = next((d for d in call("GET", "/datasources")[1].get("items", [])
                        if d["code"] == code), {})
        if current.get("table_count"):
            continue
        st, scan = call("POST", f"/datasources/{ds['id']}/introspect?wait=true", timeout=600)
        ok = st == 200 and (scan or {}).get("status") == "succeeded"
        scans[code] = {"ok": ok, "summary": (scan or {}).get("summary")}
        print(f"{'PASS' if ok else 'FAIL'} {code:<8} 扫描 {json.dumps((scan or {}).get('summary'), ensure_ascii=False)[:120]}")
        if not ok:
            failures.append(f"{code}: 元数据扫描失败")

    status, final = call("GET", "/datasources")
    table_counts = {d["code"]: d.get("table_count") for d in final.get("items", []) if d["code"] in wanted}
    result = {
        "ran_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "base": args.base,
        "created": created,
        "existing": sorted(set(wanted) - set(created)),
        "tests": tests,
        "scans": scans,
        "table_counts": table_counts,
        "failures": failures,
        "ok": not failures,
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"\n数据源 {len(wanted)} 个 · 新建 {len(created)} · 失败 {len(failures)} · 证据 {args.out}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
