"""联邦查询策略闭环验收：直接预览、已保存视图、策略无法落地时 fail closed。

前置：Core 与 AI Plane 已启动，Demo 数据已初始化。
运行：python3 tools/e2e_policy_federation.py --base http://127.0.0.1:3110
输出：docs/acceptance/evidence/closure/policy-enforcement.json
"""
import argparse
import json
import os
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar


def client(base, username):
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
            with opener.open(req) as response:
                raw = response.read().decode("utf-8")
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            raw = error.read().decode("utf-8")
            return error.code, json.loads(raw) if raw else None

    status, result = call("POST", "/auth/login", {"username": username, "password": "demo123"})
    assert status == 200, result
    return call


def check(ok, name, detail, steps):
    steps.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'} {name}: {json.dumps(detail, ensure_ascii=False)}")
    assert ok, (name, detail)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:3110")
    parser.add_argument(
        "--out",
        default="docs/acceptance/evidence/closure/policy-enforcement.json",
    )
    args = parser.parse_args()
    admin = client(args.base, "admin")
    analyst = client(args.base, "zhangwei")
    stamp = str(int(time.time()))
    region_sql = (
        'SELECT region_name, count(*) AS row_count '
        'FROM erp.public.region GROUP BY region_name ORDER BY region_name'
    )
    unresolved_sql = 'SELECT order_id FROM erp.public.sales_order ORDER BY order_id'
    steps = []
    created = []

    try:
        status, result = analyst("POST", "/federation/preview", {
            "sql": region_sql, "sources": ["erp"], "limit": 100
        })
        check(status == 403, "preview.edit_permission", {
            "status": status, "error": result
        }, steps)

        status, result = admin("POST", "/federation/views", {
            "code": "e2e_policy_region_" + stamp[-8:],
            "name": "策略下推验收视图",
            "sql": region_sql,
            "sources": ["erp"],
            "max_rows": 100,
        })
        check(status == 201, "saved_view.create", {"status": status, "body": result}, steps)
        created.append(result["id"])
        status, result = analyst("POST", f"/federation/views/{created[-1]}/query", {"limit": 100})
        check(status == 200 and result.get("rows") == [["华东大区", 1]],
              "saved_view.row_policy", {"status": status, "rows": result.get("rows"),
                                        "policy_applied": result.get("policy_applied")}, steps)
        applied = result.get("policy_applied", [])
        check(sum(item.get("row_filters", 0) for item in applied) == 1,
              "saved_view.policy_reported", applied, steps)

        status, result = admin("POST", "/federation/views", {
            "code": "e2e_policy_closed_" + stamp[-8:],
            "name": "策略缺失拒绝验收视图",
            "sql": unresolved_sql,
            "sources": ["erp"],
            "max_rows": 20,
        })
        check(status == 201, "fail_closed_view.create", {"status": status}, steps)
        created.append(result["id"])
        status, result = analyst("POST", f"/federation/views/{created[-1]}/query", {"limit": 20})
        code = (result or {}).get("error", {}).get("code")
        check(status == 422 and code == "federation.policy_unresolved",
              "saved_view.fail_closed", {"status": status, "error": result}, steps)
    finally:
        for view_id in reversed(created):
            admin("DELETE", f"/federation/views/{view_id}")

    output = {
        "ran_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "base": args.base,
        "pass": sum(1 for step in steps if step["ok"]),
        "total": len(steps),
        "steps": steps,
        "cleanup": {"deleted_view_ids": created},
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as file:
        json.dump(output, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print(f"\n{output['pass']}/{output['total']} 通过；证据：{args.out}")


if __name__ == "__main__":
    main()
