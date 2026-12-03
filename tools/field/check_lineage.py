"""Verify document → table → pipeline → release → API with independent PostgreSQL results."""
import argparse
import base64
import json
import uuid
from pathlib import Path
from urllib.request import Request, urlopen

from bench import client
from prepare import query

FIXTURE = Path(__file__).with_name("fixtures") / "纸箱质检" / "纸板厚度抽检单.docx"


def graph(table, narrow=False):
    nodes = [
        ("source", "source", {"datasource": "sprint_volume", "schema_name": "field_bench", "table": table}),
        ("fields", "select", {"columns": "col_1 AS batch_no\ncol_2 AS inspected_on\ncol_3 AS thickness\ncol_4 AS disposition"}),
        ("measured", "quality", {"condition": "thickness IS NOT NULL"}),
        ("threshold", "filter", {"condition": "thickness >= $min_mm" + (" AND thickness < 1.15" if narrow else "")}),
        ("out", "output", {"params": [{"name": "min_mm", "type": "number", "default": 1.0}]}),
    ]
    return {"nodes": [{"id": k, "type": typ, "config": cfg, "x": 40 + i * 195, "y": 120}
                      for i, (k, typ, cfg) in enumerate(nodes)],
            "edges": [{"id": f"e{i}", "source": a[0], "target": b[0]}
                      for i, (a, b) in enumerate(zip(nodes, nodes[1:]))]}


def denied(fn, *args, expected=404):
    try:
        fn(*args)
    except RuntimeError as exc:
        if f"HTTP {expected} " in str(exc):
            return expected
        raise
    raise AssertionError(f"应返回 {expected}")


def batches(result):
    idx = [c["name"] for c in result["columns"]].index("batch_no")
    assert not result["truncated"]
    return sorted(row[idx] for row in result["rows"])


def neighbors(result, direction, kind):
    return [n for n in result[direction] if n["kind"] == kind]


def run(base):
    call, modeler, analyst = (client(base, user) for user in ("admin", "lisi", "qa_wang"))
    sid = next(s["id"] for s in call("GET", "/datasources")["items"] if s["code"] == "sprint_volume")
    suffix = uuid.uuid4().hex[:7]
    table, slug = "carton_review_" + suffix, "carton-release-" + suffix
    payload = {"file_name": FIXTURE.name, "content_base64": base64.b64encode(FIXTURE.read_bytes()).decode(),
               "schema_name": "field_bench", "table": table, "create": True}
    loaded = call("POST", f"/datasources/{sid}/parse/load", payload)
    doc_id = loaded["document"]["id"]
    assert loaded["inserted"] == loaded["total_rows"] == 4
    full = "field_bench." + table
    def baseline(predicate):
        return query(f"SELECT col_1 FROM {full} WHERE {predicate} ORDER BY col_1").splitlines()
    before = baseline("col_3 >= 1.00")
    after = baseline("col_3 >= 1.00 AND col_3 < 1.15")
    assert before == ["0007", "0830"] and after == ["0830"]
    base_graph, new_graph = graph(table), graph(table, True)
    pipeline = call("POST", "/pipelines", {"code": "carton_" + suffix, "name": "纸板厚度放行复核 · " + suffix,
                                          "graph": base_graph, "status": "active"})
    pid = pipeline["id"]
    api_body = {"slug": slug, "name": "纸板批次放行查询 · " + suffix, "method": "get", "max_rows": 100}
    first = call("POST", f"/pipelines/{pid}/publish", api_body)
    api_id = first["id"]
    def external(value):
        req = Request(base + f"/api/open/v1/{slug}?min_mm={value}",
                      headers={"Authorization": "Bearer " + first["token"]})
        with urlopen(req, timeout=60) as r:
            return json.load(r)
    assert batches(external(1)) == before
    call("PATCH", f"/pipelines/{pid}", {"graph": new_graph})
    assert batches(external(1)) == before
    second = call("POST", f"/pipelines/{pid}/publish", api_body)
    assert second["version"] == 2 and batches(external(1)) == after and batches(external(1.1)) == []
    prefix = "/assets/lineage"
    api_path = f"{prefix}/api/{api_id}"
    api_detail = call("GET", api_path)
    call_rows = sorted(int(r["row_count"]) for r in api_detail["calls"])
    assert call_rows == [0, 1] and all(r["version"] == 2 for r in api_detail["calls"])
    releases = neighbors(api_detail, "upstream", "release")
    r1, r2 = sorted(releases, key=lambda r: r["version"])
    assert not r1["current"] and r2["current"] and [r["pipeline_revision"] for r in (r1, r2)] == [1, 2]
    v1_calls = call("GET", f"{prefix}/release/{r1['id']}")["calls"]
    assert [int(r["row_count"]) for r in v1_calls] == [2, 2]
    def replay(caller, kind, asset, revision, step):
        return caller("POST", f"{prefix}/{kind}/{asset}/records", {"revision": revision, "step": step, "params": {"min_mm": 1}})
    assert batches(replay(call, "release", r1["id"], 1, "out")) == before
    assert batches(replay(call, "release", r2["id"], 2, "out")) == after
    sample = replay(call, "release", r2["id"], 2, "measured")
    decisions = {r[1]: r[0] for r in sample["rows"]}
    assert decisions == {"0007":"保留","0021":"剔除","0104":"保留","0830":"保留"}
    threshold = replay(call, "release", r2["id"], 2, "threshold")
    assert {r[1]:r[0] for r in threshold["rows"]} == {"0007":"剔除","0104":"剔除","0830":"保留"}
    rpath = f"{prefix}/release/{r2['id']}"
    physical, = neighbors(call("GET", rpath), "upstream", "table")
    tpath = f"{prefix}/table/{physical['id']}"
    table_result = call("GET", tpath)
    assert neighbors(table_result,"upstream","document")[0]["id"] == doc_id
    assert pid in [r["id"] for r in neighbors(table_result,"downstream","pipeline")]
    assert not neighbors(modeler("GET", tpath), "upstream", "document")
    assert batches(replay(modeler, "release", r2["id"], 2, "out")) == after
    denied(modeler,"GET", f"{prefix}/document/{doc_id}")
    denied(analyst,"GET",tpath)
    denied(analyst,"GET",api_path)
    denied(analyst,"GET",rpath)
    denied(replay,analyst,"release",r2["id"],2,"out")
    # On the isolated evaluation database only, exercise both states of the analyst grant.
    grant = {"role": "analyst", "datasource": "sprint_volume"}
    try:
        call("POST", "/admin/grants/datasource", {**grant, "granted": True})
        assert batches(replay(analyst, "release", r2["id"], 2, "out")) == after
        assert not neighbors(analyst("GET", tpath), "upstream", "document")
        denied(analyst, "GET", f"{prefix}/document/{doc_id}")
    finally:
        call("POST", "/admin/grants/datasource", {**grant, "granted": False})
    denied(analyst, "GET", rpath)
    # Draft switches to a source visible to the analyst. Published permissions must stay frozen.
    other = {"nodes":[{"id":"s","type":"source","config":{"datasource":"erp","schema_name":"public","table":"customers"}},
                      {"id":"o","type":"output","config":{}}],
             "edges":[{"id":"e","source":"s","target":"o"}]}
    try:
        call("PATCH",f"/pipelines/{pid}",{"graph":other})
        assert not neighbors(analyst("GET",f"{prefix}/pipeline/{pid}"), "downstream", "release")
        assert not any(i["identifier"] == "/api/open/v1/" + slug for i in analyst("GET","/assets")["items"])
        denied(analyst,"GET",api_path)
        assert batches(external(1)) == after
    finally:
        current = call("PATCH",f"/pipelines/{pid}",{"graph":new_graph})
    denied(replay,call,"pipeline",pid,2,"out",expected=409)
    # Metadata rescan allocates new catalog row IDs. Qualified table lineage stays addressable.
    call("POST",f"/datasources/{sid}/introspect?wait=true")
    assert call("GET",tpath)["asset"]["identifier"] == "sprint_volume." + full
    assert any(n["id"] == physical["id"] for n in neighbors(call("GET", f"{prefix}/document/{doc_id}"), "downstream", "table"))
    return {"api_id":api_id,"api_name":api_body["name"],"api_path":"/api/open/v1/"+slug,"pipeline_id":pid,
            "pipeline_name":pipeline["name"],"current_revision":current["revision"],"document_id":doc_id,
            "filename":FIXTURE.name,"table":physical,"releases":[r1,r2],"quality_decisions":decisions,
            "v2_audited_call_row_counts":call_rows,"v1_database_and_api":before,"v2_database_and_api":after,"v2_min_1_1":[],
            "authorized_analyst_batches":after,"analyst_grant_restored":True,"nonowner_document":404,"unauthorized_release_detail_and_replay":404,"stale_revision":409,
            "visible_draft_does_not_expose_hidden_release":True,"table_url_survives_rescan":True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    checks = run(args.base.rstrip("/"))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(checks, ensure_ascii=False, indent=2)+"\n")
    print("双向关联、两次发布、逐行判定、独立回读及角色校验通过")
