"""低代码质量链 → 试算 → 保存 → 发布 → 对外 API/文档闭环验收。

前置：Core 与 AI Plane 已启动，Demo 数据已初始化。
运行：python3 tools/e2e_pipeline_api.py --base http://127.0.0.1:3110
输出：docs/acceptance/evidence/closure/pipeline-api.json
"""
import argparse
import json
import os
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar


class JsonClient:
    def __init__(self, base):
        self.base = base.rstrip("/")
        jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def call(self, method, path, body=None, token=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(
            self.base + path,
            method=method,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers=headers,
        )
        try:
            with self.opener.open(request) as response:
                raw = response.read().decode("utf-8")
                content_type = response.headers.get("Content-Type", "")
                data = json.loads(raw) if "json" in content_type and raw else raw
                return response.status, data
        except urllib.error.HTTPError as error:
            raw = error.read().decode("utf-8")
            content_type = error.headers.get("Content-Type", "")
            data = json.loads(raw) if "json" in content_type and raw else raw
            return error.code, data


def graph():
    nodes = [
        {"id": "s1", "type": "source", "x": 40, "y": 80,
         "config": {"datasource": "erp", "schema_name": "public", "table": "sales_order_line"}},
        {"id": "q1", "type": "quality", "x": 230, "y": 80,
         "config": {"condition": "line_id IS NOT NULL AND amount_excl_tax >= 0"}},
        {"id": "d1", "type": "derive", "x": 420, "y": 80,
         "config": {"expressions": "amount_excl_tax * 1.0 AS normalized_amount"}},
        {"id": "u1", "type": "deduplicate", "x": 610, "y": 80,
         "config": {"keys": "line_id", "order_by": "line_id DESC"}},
        {"id": "o1", "type": "output", "x": 800, "y": 80,
         "config": {"params": []}},
    ]
    edges = [
        {"id": "e1", "source": "s1", "target": "q1"},
        {"id": "e2", "source": "q1", "target": "d1"},
        {"id": "e3", "source": "d1", "target": "u1"},
        {"id": "e4", "source": "u1", "target": "o1"},
    ]
    return {"nodes": nodes, "edges": edges}


def check(ok, name, detail, steps):
    steps.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'} {name}: {json.dumps(detail, ensure_ascii=False)}")
    assert ok, (name, detail)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:3110")
    parser.add_argument("--out", default="docs/acceptance/evidence/closure/pipeline-api.json")
    args = parser.parse_args()
    client = JsonClient(args.base)
    steps = []
    status, login = client.call("POST", "/api/v1/auth/login", {"username": "admin", "password": "demo123"})
    check(status == 200, "login", {"status": status}, steps)
    stamp = str(int(time.time()))
    code = "e2e_quality_" + stamp[-8:]
    slug = "quality_" + stamp[-8:]
    pipeline_id = None

    try:
        status, result = client.call("POST", "/api/v1/pipelines", {
            "code": code,
            "name": "质量治理发布闭环",
            "description": "质量校验、派生字段、去重与开放 API 验收",
            "graph": graph(),
        })
        check(status == 201, "pipeline.create", {"status": status, "code": code}, steps)
        pipeline_id = result["id"]
        check(set(result.get("sources", [])) == {"erp"}, "pipeline.source_bound", {
            "sources": result.get("sources")
        }, steps)

        status, preview = client.call("POST", f"/api/v1/pipelines/{pipeline_id}/preview", {
            "graph": graph(), "limit": 5
        })
        sql = preview.get("sql", "") if isinstance(preview, dict) else ""
        check(status == 200 and preview.get("row_count") == 5, "pipeline.preview", {
            "status": status, "row_count": preview.get("row_count")
        }, steps)
        check("normalized_amount" in sql and "row_number()" in sql.lower(),
              "pipeline.quality_sql", {"contains_derive": "normalized_amount" in sql,
                                        "contains_deduplicate": "row_number()" in sql.lower()}, steps)

        status, published = client.call("POST", f"/api/v1/pipelines/{pipeline_id}/publish", {
            "slug": slug, "name": "质量治理数据 API", "max_rows": 50
        })
        token = published.get("token") if isinstance(published, dict) else None
        api_id = published.get("id") if isinstance(published, dict) else None
        check(status == 200 and token and api_id, "api.publish", {
            "status": status, "slug": slug, "token_prefix": published.get("token_prefix")
        }, steps)

        status, unauthorized = client.call("GET", f"/api/open/v1/{slug}?limit=3")
        code_unauthorized = (unauthorized or {}).get("error", {}).get("code") if isinstance(unauthorized, dict) else None
        check(status == 401 and code_unauthorized == "api.unauthorized", "api.reject_without_token", {
            "status": status, "code": code_unauthorized
        }, steps)

        status, called = client.call("GET", f"/api/open/v1/{slug}?limit=3", token=token)
        check(status == 200 and called.get("row_count") == 3, "api.call", {
            "status": status, "row_count": called.get("row_count"), "api": called.get("api")
        }, steps)

        status, rotated = client.call("POST", f"/api/v1/data-apis/{api_id}/token")
        new_token = rotated.get("token") if isinstance(rotated, dict) else None
        check(status == 200 and new_token and new_token != token, "api.rotate_token", {
            "status": status, "token_prefix": rotated.get("api", {}).get("token_prefix")
        }, steps)
        status, _ = client.call("GET", f"/api/open/v1/{slug}?limit=1", token=token)
        check(status == 401, "api.old_token_revoked", {"status": status}, steps)
        status, called = client.call("GET", f"/api/open/v1/{slug}?limit=1", token=new_token)
        check(status == 200 and called.get("row_count") == 1, "api.new_token_works", {
            "status": status, "row_count": called.get("row_count")
        }, steps)

        status, docs = client.call("GET", "/api/open/docs")
        check(status == 200 and f"/api/open/v1/{slug}" in docs, "api.docs", {
            "status": status, "contains_path": f"/api/open/v1/{slug}" in docs
        }, steps)
        status, spec = client.call("GET", "/api/open/openapi.json")
        path = f"/api/open/v1/{slug}"
        check(status == 200 and path in spec.get("paths", {}), "api.openapi", {
            "status": status, "contains_path": path in spec.get("paths", {})
        }, steps)
    finally:
        if pipeline_id is not None:
            client.call("DELETE", f"/api/v1/pipelines/{pipeline_id}")

    output = {
        "ran_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "base": args.base,
        "pass": sum(1 for step in steps if step["ok"]),
        "total": len(steps),
        "steps": steps,
        "cleanup": {"deleted_pipeline_id": pipeline_id},
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as file:
        json.dump(output, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print(f"\n{output['pass']}/{output['total']} 通过；证据：{args.out}")


if __name__ == "__main__":
    main()
