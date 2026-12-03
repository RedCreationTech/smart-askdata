"""从纠正后的 CSV 到可调用的治理 API，核对各阶段主键与预先冻结的真值。"""
import argparse
import base64
import json
import uuid
from pathlib import Path
from urllib.request import Request, urlopen
from bench import client, source
from prepare import query

FIXTURES = Path(__file__).with_name("fixtures")


def rows(result):
    columns = [col["name"] if isinstance(col, dict) else col for col in result["columns"]]
    return sorted(int(row[columns.index("sample_id")]) for row in result["rows"])


def run(args, evidence):
    call = client(args.base)
    sid, _ = source(call, args.pg_host)
    suffix = uuid.uuid4().hex[:10]
    table = "batch_" + suffix
    payload = base64.b64encode((FIXTURES / "inspections.csv").read_bytes()).decode()
    expected = json.loads((FIXTURES / "expected.json").read_text())
    loaded = call("POST", f"/datasources/{sid}/parse/load", {"file_name": "inspections.csv",
                  "content_base64": payload, "schema_name": "field_bench", "table": table, "create": True})
    evidence.update(input_table=table, inserted=loaded["inserted"], profile=loaded["governance"]["ok"])
    nodes = [{"id": "s", "type": "source", "config": {"datasource": "sprint_volume", "schema_name": "field_bench", "table": table}},
             {"id": "q", "type": "quality", "config": {"condition": expected["quality_condition"]}},
             {"id": "d", "type": "deduplicate", "config": {"keys": expected["deduplicate_key"], "order_by": expected["retention_order"]}},
             {"id": "o", "type": "output", "config": {"params": []}}]
    def graph(nodes):
        return {"nodes": nodes, "edges": [{"id": a["id"] + b["id"], "source": a["id"], "target": b["id"]}
                                          for a, b in zip(nodes, nodes[1:])]}
    pipeline = call("POST", "/pipelines", {"code": "sprint_" + suffix, "name": "批次复检治理 " + suffix, "graph": graph(nodes)})
    pid = pipeline["id"]
    def preview(selected):
        result = call("POST", f"/pipelines/{pid}/preview", {"graph": graph(selected), "limit": 100})
        if result.get("truncated"):
            raise ValueError("预览被截断")
        return rows(result)
    evidence["quality_ids"] = preview(nodes[:2] + nodes[-1:])
    evidence["deduplicated_ids"] = preview(nodes)
    slug = "batch_" + suffix
    published = call("POST", f"/pipelines/{pid}/publish", {"slug": slug, "name": "已复核批次 " + suffix, "max_rows": 100})
    endpoint = "/api/open/v1/" + slug
    req = Request(args.base + endpoint, headers={"Authorization": "Bearer " + published["token"]})
    with urlopen(req, timeout=60) as resp:
        evidence["api_ids"] = rows(json.load(resp))
    with urlopen(args.base + "/api/open/openapi.json", timeout=30) as docs:
        evidence["documented"] = endpoint in json.load(docs)["paths"]
    evidence["catalog_found"] = any(a["identifier"] == endpoint for a in call("GET", "/assets")["items"])
    reader = client(args.base, "qa_wang")
    def can_find():
        return any(asset["identifier"] == endpoint for asset in reader("GET", "/assets")["items"])
    already_allowed = any(s["code"] == "sprint_volume" for s in reader("GET", "/federation/catalog")["sources"])
    evidence["reader_visibility_before"] = can_find()
    try:
        if not already_allowed:
            call("POST", "/admin/grants/datasource", {"role": "analyst", "datasource": "sprint_volume", "granted": True})
        evidence["reader_visibility_authorized"] = can_find()
    finally:
        if not already_allowed:
            call("POST", "/admin/grants/datasource", {"role": "analyst", "datasource": "sprint_volume", "granted": False})
    evidence["reader_visibility_restored"] = (can_find() == already_allowed)
    evidence["reader_check"] = (evidence["reader_visibility_before"] == already_allowed
                                and evidence["reader_visibility_authorized"] and evidence["reader_visibility_restored"])
    evidence["source_rows"] = int(query(f"select count(*) from field_bench.{table}"))
    evidence["endpoint"] = endpoint
    evidence["passed"] = (evidence["source_rows"] == evidence["inserted"] == expected["source_rows"]
                          and evidence["quality_ids"] == expected["quality_kept_ids"]
                          and evidence["api_ids"] == evidence["deduplicated_ids"] == expected["published_ids"]
                          and evidence["documented"] and evidence["catalog_found"] and evidence["profile"] and evidence["reader_check"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", required=True)
    ap.add_argument("--pg-host", default="127.0.0.1")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    evidence = {"passed": False}
    try:
        run(args, evidence)
    except Exception as exc:
        evidence["error"] = str(exc)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8")
    print(evidence)
    raise SystemExit(0 if evidence["passed"] else 1)
