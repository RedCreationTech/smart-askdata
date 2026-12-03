"""Prepare the isolated reader and compare page, cookie-client and Bearer calls to direct SQL."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
from datetime import datetime
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from bench import client
from prepare import query

ROOT = Path(__file__).resolve().parents[2]
PREVIOUS = Path(os.environ.get("FIELD_QC_PROOF", ROOT / "artifacts/现场赛冲刺/Mac拖拽治理/数据库核对.json"))
ROLE = "qc_api_reader"
USER = "qc_release_reader"
CREDENTIAL = ROOT / "tools/local/.run/qc-api-reader.password"
CASES = {"0": [3,4,9,11,13], "1.25": [3,11,13], "1.90": [11,13], "2.01": []}


def dump(file, data):
    file.write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n")


def prepare(base, scenes):
    admin = client(base)
    users = admin("GET", "/admin/users")
    role = next((r for r in users["roles"] if r["code"] == ROLE),None)
    if not role:
        role = admin("POST","/admin/roles",{"code":ROLE,"name":"质检接口使用者","permissions":["ask"]})
    assert set(role["permissions"]) == {"ask"}
    user = next((u for u in users["items"] if u["username"]==USER),None)
    if not user:
        if not CREDENTIAL.exists():
            with os.fdopen(os.open(CREDENTIAL,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w") as f:
                f.write(secrets.token_urlsafe(24))
        admin("POST","/admin/users",{"username":USER,"display_name":"来料质检业务员","password":CREDENTIAL.read_text().strip(),"roles":[ROLE]})
    who = client(base,USER,CREDENTIAL.read_text().strip())("GET","/me")
    assert set(who["roles"])=={ROLE} and set(who["permissions"])=={"ask"}
    admin("POST","/admin/grants/datasource",{"role":ROLE,"datasource":"sprint_volume","granted":True})
    previous = json.loads(PREVIOUS.read_text())
    p = admin("GET",f"/pipelines/{previous['pipeline']['id']}")
    orig = previous["pipeline"]
    # Rerunning a published acceptance flow is allowed only on the same graph and fixture.
    assert p["code"]==orig["code"] and p["graph"]["edges"]==orig["graph"]["edges"]
    for n,old in zip(p["graph"]["nodes"],orig["graph"]["nodes"]):
        assert n["id"]==old["id"] and (n["type"]=="output" or n==old)
    table = next(n["config"]["table"] for n in p["graph"]["nodes"] if n["type"]=="source")
    assert re.fullmatch(r"carton_qc_\d{14}",table)
    items=admin("GET","/assets")["items"]
    docs = next(a for a in items if a["category"]=="原始文档")
    view = next(a for a in items if a["category"]=="逻辑视图")
    fixture={"run":datetime.now().strftime("%Y%m%d%H%M%S"),"pid":p["id"],"previous_revision":orig["revision"],
        "name":p["name"],"code":p["code"],"table":table,"slug":f"carton-qc-release-{p['id']}",
        "api_name":"纸板来料合格批次查询"+(f" · 编排{p['id']}" if os.getenv("FIELD_QC_PROOF") else ""),"reader":USER,"cases":CASES,
        "catalog_examples":{"document":docs["identifier"],"view":view["identifier"]}}
    scenes.mkdir(exist_ok=True,parents=True)
    dump(scenes/"fixture.json",fixture)


def truth(f, out):
    table=f["table"]
    assert re.fullmatch(r"carton_qc_\d{14}",table)
    rel="field_bench."+table
    sql=f"""WITH retained AS (
  SELECT DISTINCT ON (upper(btrim(batch_raw))) t.*, upper(btrim(batch_raw)) AS batch_key,
         thickness_um::numeric * 0.001 AS thickness_mm
  FROM {rel} AS t
  WHERE nullif(btrim(batch_raw),'') IS NOT NULL AND score BETWEEN 60 AND 100
  ORDER BY upper(btrim(batch_raw)), revision DESC, sample_id DESC
), thresholds(mm) AS (VALUES (0::numeric),(1.25),(1.90),(2.01))
SELECT json_object_agg(mm::text, (SELECT coalesce(json_agg(row_to_json(r) ORDER BY sample_id),'[]')
  FROM retained r WHERE r.thickness_mm >= mm)) FROM thresholds"""
    expected=json.loads(query(sql))
    original=json.loads(PREVIOUS.read_text())["raw_after"]
    raw=json.loads(query(f"SELECT json_agg(row_to_json(t) ORDER BY sample_id) FROM {rel} t"))
    assert raw==original
    assert {v:[r["sample_id"] for r in rows] for v,rows in expected.items()}==CASES
    (out/"独立核对.sql").write_text(sql+";\n")
    return expected


def verify(base, scenes, out, tokens):
    f=json.loads((scenes/"fixture.json").read_text())
    out.mkdir(exist_ok=True,parents=True)
    rows=truth(f,out)
    read=lambda c:json.loads((scenes/(c+".json")).read_text())["checks"]
    version=read("publish")["version"]
    page=read("business")
    assert page["records"]==rows
    caller=client(base,USER,CREDENTIAL.read_text().strip())
    public=base+"/api/open/v1/"+f["slug"]
    path="/published/"+f["slug"]+"/call"
    def external(method,token,value):
        post=method=="POST"
        req=Request(public+("" if post else "?min_mm="+value),method=method,
                    data=json.dumps({"params":{"min_mm":value}}).encode() if post else None,
                    headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
        try:
            with urlopen(req,timeout=40) as r:return r.status,json.load(r)
        except HTTPError as e:return e.code,json.load(e)
    def normalize(j):
        assert j["api"]["version"]==version and not j["truncated"] and j["row_count"]==len(j["rows"])
        cols=[c["name"] for c in j["columns"]]
        return sorted([dict(zip(cols,r)) for r in j["rows"]],key=lambda r:r["sample_id"])
    checks=[]
    for method in ("GET","POST"):
        for value,expected in rows.items():
            if method=="GET": j=caller("GET",path+"?min_mm="+value)
            else:j=caller("POST",path,{"params":{"min_mm":value}})
            assert normalize(j)==expected
            status,j=external(method,tokens["new"],value)
            assert status==200 and normalize(j)==expected
            checks.append({"method":method,"min_mm":value,"account":200,"external":status,"matched_rows":len(expected)})
    old_status,_=external("GET",tokens["old"],"1.25")
    missing,_=external("GET","","1.25")
    invalid,j=external("POST",tokens["new"],"不是数字")
    assert old_status==missing==401 and invalid==422
    spec=json.load(urlopen(base+"/api/open/openapi.json"))["paths"]["/api/open/v1/"+f["slug"]]
    assert set(spec)=={"get","post"} and any(p["name"]=="min_mm" and p["schema"]["type"]=="number" for p in spec["get"]["parameters"])
    defaults = [next(p for p in spec["get"]["parameters"] if p["name"]=="min_mm")["schema"]["default"],
                spec["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["min_mm"]["default"]]
    assert all(type(value) in (int,float) and value==0 for value in defaults)
    # This role belongs exclusively to the isolated acceptance reader. Reuse its login cookie.
    admin=client(base)
    api_id=read("publish")["id"]
    lineage=admin("GET",f"/assets/lineage/api/{api_id}")
    releases=[{k:r[k] for k in ("id","version","current","pipeline_revision")} for r in lineage["upstream"] if r["kind"]=="release"]
    serving=[r for r in releases if r["current"]]
    assert len(serving)==1 and serving[0]["version"]==version
    assert serving[0]["id"]==read("lineage")["version_id"] and serving[0]["pipeline_revision"]==read("publish")["pipeline_revision"]
    members=[u["username"] for u in admin("GET","/admin/users")["items"] if ROLE in u["roles"]]
    assert members==[USER]
    grant={"role":ROLE,"datasource":"sprint_volume"}
    def visible():
        return any(a["identifier"]=="/api/open/v1/"+f["slug"] for a in caller("GET","/assets")["items"])
    assert visible()
    try:
        admin("POST","/admin/grants/datasource",{**grant,"granted":False})
        assert not visible()
        try:
            caller("GET",path+"?min_mm=1.25")
        except RuntimeError as e:
            assert "HTTP 404 " in str(e)
        else:
            raise AssertionError("撤权后仍可调用")
    finally:
        admin("POST","/admin/grants/datasource",{**grant,"granted":True})
    assert visible() and normalize(caller("GET",path+"?min_mm=1.25"))==rows["1.25"]
    dump(out/"独立客户端与数据库核对.json",{"run":f["run"],"account":USER,"source":f["table"],"source_unchanged_rows":13,
        "version":version,"releases":releases,"sql_rows":rows,"account_and_bearer_comparisons":checks,"old_token":old_status,
        "same_session_grant":{"revoked":404,"hidden_when_revoked":True,"restored":200,"restored_ids":CASES["1.25"]},"missing_token":missing,"invalid_number":invalid,"openapi_methods":list(spec),"openapi_defaults":defaults})


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("action",choices=["prepare","verify"])
    cli.add_argument("scenes",type=Path)
    cli.add_argument("out",type=Path)
    cli.add_argument("--base",default="http://127.0.0.1:3111")
    args=cli.parse_args()
    if args.action=="prepare":prepare(args.base,args.scenes)
    else:
        import sys
        verify(args.base,args.scenes,args.out,json.load(sys.stdin))
