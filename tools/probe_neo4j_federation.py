"""实测探查: Neo4j 图源能否进入联邦逻辑视图 (指标4 的 4-B2 加分项)。

不写证据包, 只把真实返回打出来, 用来判断 4-B2 是否已实现。
运行: python3 tools/probe_neo4j_federation.py --base http://127.0.0.1:3110
"""
import argparse
import json
import urllib.error
import urllib.request
from http.cookiejar import CookieJar


def client(base):
    jar = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def call(method, path, body=None):
        req = urllib.request.Request(
            base + "/api/v1" + path,
            method=method,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers={"Content-Type": "application/json"},
        )
        try:
            with opener.open(req) as r:
                raw = r.read().decode("utf-8")
                return r.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8")
            return e.code, json.loads(raw) if raw else None

    status, result = call("POST", "/auth/login", {"username": "admin", "password": "demo123"})
    assert status == 200, result
    return call


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:3110")
    args = ap.parse_args()
    call = client(args.base)

    status, sources = call("GET", "/datasources")
    items = sources.get("items") or sources if isinstance(sources, dict) else sources
    print("== 数据源类型 ==")
    neo = None
    for s in (items or []):
        print(f"  {s.get('code')} · {s.get('name')} · {s.get('type')}")
        if str(s.get("type", "")).lower().startswith("neo4j"):
            neo = s.get("code")

    if not neo:
        print("!! 没有 Neo4j 数据源, 4-B2 无从谈起")
        return

    status, cat = call("GET", "/federation/catalog")
    entry = next((x for x in cat.get("sources", []) if x.get("code") == neo), None)
    print(f"\n== 联邦目录里的 {neo} ==")
    print("   在目录中:", bool(entry), "| 可选表数:", len(entry.get("tables", [])) if entry else 0)

    # 1) Neo4j 单独作为联邦源
    for label, sql, srcs in [
        ("仅 Neo4j", f'SELECT * FROM "{neo}".neo4j.any LIMIT 5', [neo]),
        ("Neo4j + 关系表跨源",
         f'SELECT * FROM "erp"."public"."sales_order" LIMIT 5', ["erp", neo]),
    ]:
        status, out = call("POST", "/federation/preview", {"sql": sql, "sources": srcs, "limit": 5})
        print(f"\n== 试算 {label} -> HTTP {status} ==")
        print("   " + json.dumps(out, ensure_ascii=False)[:400])


if __name__ == "__main__":
    main()
