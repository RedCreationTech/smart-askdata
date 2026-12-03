"""低代码质量链 → 试算 → 保存 → 发布 → 对外 API/文档闭环验收。

前置：Core 与 AI Plane 已启动，Demo 数据已初始化。
运行：python3 tools/e2e_pipeline_api.py --base http://127.0.0.1:3110
输出：docs/acceptance/evidence/closure/pipeline-api.json
"""
import argparse
import json
import os
import sys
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
    parser.add_argument("--postgres-baseline", action="store_true",
                        help="使用本机 Demo ERP 的 PostgreSQL 直连结果核对分页，凭据从环境读取")
    args = parser.parse_args()
    client = JsonClient(args.base)
    steps = []
    status, login = client.call("POST", "/api/v1/auth/login", {"username": "admin", "password": "demo123"})
    check(status == 200, "login", {"status": status}, steps)
    stamp = str(int(time.time()))
    code = "e2e_quality_" + stamp[-8:]
    slug = "quality_" + stamp[-8:]
    pipeline_id = None
    extra_pipeline_ids = []
    failure = None
    cleanup_results = []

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

        page_ids = []
        for offset in (0, 3):
            status, page = client.call("GET", f"/api/open/v1/{slug}?limit=3&offset={offset}"
                                       "&sort_by=line_id&sort_order=asc", token=token)
            names = [c.get("name") if isinstance(c, dict) else c for c in page.get("columns", [])]
            ids = [r[names.index("line_id")] for r in page.get("rows", [])] if "line_id" in names else []
            check(status == 200 and len(ids) == 3 and page.get("offset") == offset,
                  f"api.page_{offset}", {"status": status, "ids": ids}, steps)
            page_ids.extend(ids)
        check(page_ids == sorted(page_ids) and len(set(page_ids)) == 6,
              "api.pages_ordered_and_distinct", {"ids": page_ids}, steps)
        status, reverse = client.call("GET", f"/api/open/v1/{slug}?limit=3&sort_by=line_id&sort_order=desc",
                                      token=token)
        names = [c.get("name") if isinstance(c, dict) else c for c in reverse.get("columns", [])]
        reverse_ids = [r[names.index("line_id")] for r in reverse.get("rows", [])] if "line_id" in names else []
        check(status == 200 and len(reverse_ids) == 3 and reverse_ids == sorted(reverse_ids, reverse=True),
              "api.descending_order", {"status": status, "ids": reverse_ids}, steps)
        status, _ = client.call("GET", f"/api/open/v1/{slug}?limit=3&offset=3", token=token)
        check(status == 422, "api.offset_requires_sort", {"status": status}, steps)

        if args.postgres_baseline:
            import psycopg2
            conn = psycopg2.connect(host=os.environ.get("PG_HOST", "127.0.0.1"),
                                    port=int(os.environ.get("PG_PORT", "55432")),
                                    dbname=os.environ.get("ERP_DB", "demo_erp"),
                                    user=os.environ.get("ERP_USER", "askdata_ro"),
                                    password=os.environ.get("ERP_PASSWORD", "askdata_ro"),
                                    connect_timeout=5)
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT DISTINCT line_id FROM sales_order_line "
                                "WHERE line_id IS NOT NULL AND amount_excl_tax >= 0 "
                                "ORDER BY line_id LIMIT 6")
                    baseline = [row[0] for row in cur.fetchall()]
                    cur.execute("SELECT DISTINCT line_id FROM sales_order_line "
                                "WHERE line_id IS NOT NULL AND amount_excl_tax >= 0 "
                                "ORDER BY line_id DESC LIMIT 3")
                    reverse_baseline = [row[0] for row in cur.fetchall()]
            finally:
                conn.close()
            check(page_ids == baseline, "api.pages_match_postgres", {"baseline": baseline}, steps)
            check(reverse_ids == reverse_baseline, "api.descending_matches_postgres",
                  {"baseline": reverse_baseline}, steps)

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

        filtered_graph = graph()
        filtered_graph["nodes"][1]["config"]["condition"] = "line_id >= $min_id"
        filtered_graph["nodes"][-1]["config"]["params"] = [{"name": "min_id", "type": "integer"}]
        sql_graph = {"nodes": [
            {"id": "v", "type": "logical_view", "x": 40, "y": 80,
             "config": {"sql": "SELECT line_id FROM erp.public.sales_order_line WHERE line_id >= $min_id",
                        "sources": ["erp"]}},
            {"id": "o", "type": "output", "x": 300, "y": 80,
             "config": {"params": [{"name": "min_id", "type": "integer"}]}}],
                     "edges": [{"id": "e", "source": "v", "target": "o"}]}
        for index, minimum in enumerate((100, 500, 900), start=2):
            extra_code = f"e2e_api{index}_{stamp[-8:]}"
            extra_slug = f"quality{index}_{stamp[-8:]}"
            status, created = client.call("POST", "/api/v1/pipelines", {
                "code": extra_code, "name": "参数过滤验收", "graph": sql_graph if index == 4 else filtered_graph})
            check(status == 201, f"api{index}.create", {"status": status}, steps)
            extra_id = created["id"]
            extra_pipeline_ids.append(extra_id)
            status, published_extra = client.call("POST", f"/api/v1/pipelines/{extra_id}/publish", {
                "slug": extra_slug, "name": "参数过滤验收", "max_rows": 50,
                "method": "get" if index == 2 else "post"})
            extra_token = published_extra.get("token") if isinstance(published_extra, dict) else None
            check(status == 200 and extra_token, f"api{index}.publish", {"status": status}, steps)
            method = "GET" if index == 2 else "POST"
            url = f"/api/open/v1/{extra_slug}"
            query = f"?limit=3&min_id={minimum}&sort_by=line_id&sort_order=asc"
            body = {"params": {"min_id": minimum}, "limit": 3,
                    "sort_by": "line_id", "sort_order": "asc"} if method == "POST" else None
            status, result = client.call(method, url if body else url + query, body=body, token=extra_token)
            names = [c.get("name") if isinstance(c, dict) else c for c in result.get("columns", [])]
            ids = [r[names.index("line_id")] for r in result.get("rows", [])] if "line_id" in names else []
            check(status == 200 and len(ids) == 3 and all(x >= minimum for x in ids),
                  f"api{index}.filter", {"status": status, "min_id": minimum, "ids": ids}, steps)
            rejected, _ = client.call("POST" if method == "GET" else "GET", url, token=extra_token)
            check(rejected == 405, f"api{index}.method_enforced", {"status": rejected}, steps)
            doc_status, published_spec = client.call("GET", "/api/open/openapi.json")
            operations = published_spec.get("paths", {}).get(f"/api/open/v1/{extra_slug}", {})
            check(doc_status == 200 and set(operations) == {method.lower()}, f"api{index}.openapi_method",
                  {"status": doc_status, "methods": list(operations)}, steps)
            if args.postgres_baseline:
                conn = psycopg2.connect(host=os.environ.get("PG_HOST", "127.0.0.1"),
                                        port=int(os.environ.get("PG_PORT", "55432")),
                                        dbname=os.environ.get("ERP_DB", "demo_erp"),
                                        user=os.environ.get("ERP_USER", "askdata_ro"),
                                        password=os.environ.get("ERP_PASSWORD", "askdata_ro"), connect_timeout=5)
                try:
                    with conn.cursor() as cur:
                        cur.execute("SELECT DISTINCT line_id FROM sales_order_line WHERE line_id >= %s "
                                    "ORDER BY line_id LIMIT 3", (minimum,))
                        expected = [row[0] for row in cur.fetchall()]
                finally:
                    conn.close()
                check(ids == expected, f"api{index}.matches_postgres", {"baseline": expected}, steps)
    except Exception as error:  # 失败也要保存部分证据；不记录可能含凭据的异常文本。
        failure = type(error).__name__
    finally:
        for cleanup_id in extra_pipeline_ids + ([pipeline_id] if pipeline_id is not None else []):
            try:
                status, _ = client.call("DELETE", f"/api/v1/pipelines/{cleanup_id}")
                ok = 200 <= status < 300
                cleanup_results.append({"pipeline_id": cleanup_id, "status": status, "ok": ok})
            except Exception as error:  # 记录清理未完成，便于人工检查。
                ok = False
                cleanup_results.append({"pipeline_id": cleanup_id, "ok": False,
                                        "error_type": type(error).__name__})
            if not ok and failure is None:
                failure = "cleanup_failed"

    output = {
        "ran_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "base": args.base,
        "pass": sum(1 for step in steps if step["ok"]),
        "total": len(steps),
        "steps": steps,
        "failure_type": failure,
        "cleanup": cleanup_results,
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as file:
        json.dump(output, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print(f"\n{output['pass']}/{output['total']} 通过；证据：{args.out}")
    return 1 if failure or output["pass"] != output["total"] else 0


if __name__ == "__main__":
    sys.exit(main())
