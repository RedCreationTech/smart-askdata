"""用已生成的程序处理未参与生成的文本，并验证不完整结果不会创建目标表。"""
import argparse
import base64
import csv
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPCookieProcessor
from http.cookiejar import CookieJar
import subprocess

HERE = Path(__file__).resolve().parent
COLUMNS = ["批号","检验日期","测量厚度","处置"]
HOLDOUT = [["0092","2026-12-01","1.35","留样"],["0715","2026-12-02",None,"待复测"],
           ["0003","2026-12-03","0.80","复核"]]


def verify(base, scenes):
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    def call(method, route, body=None):
        req=Request(base.rstrip("/")+"/api/v1"+route,method=method,
                    data=json.dumps(body,ensure_ascii=False).encode() if body is not None else None,
                    headers={"Content-Type":"application/json"})
        try:
            with opener.open(req,timeout=180) as resp:
                return resp.status,json.load(resp)
        except HTTPError as exc:
            return exc.code,json.load(exc)
    status,_=call("POST","/auth/login",{"username":"admin","password":os.environ["FIELD_APP_PASSWORD"]})
    assert status==200
    status,data=call("GET","/datasources")
    assert status==200
    dst=next(d for d in data["items"] if d["name"]=="现场赛容量样本")
    persisted=json.loads((scenes/"txt.json").read_text())
    run=persisted["run"]
    assert re.fullmatch(r"\d{10,14}",run)
    txt=persisted["checks"]["generation"]
    file=HERE/"fixtures/纸箱质检/留出交班摘录.txt"
    digest=lambda data:sha256(data).hexdigest()
    status,frame=call("POST","/parse/run",{"file_name":file.name,"content_base64":base64.b64encode(file.read_bytes()).decode(),
                                        "code":txt["code"]})
    assert status==200 and frame["columns"]==COLUMNS[:3]+["处置结论"] and frame["rows"]==HOLDOUT
    checks={"holdout":{"file":file.name,"sha256":digest(file.read_bytes()),"code_sha256":txt["code_sha256"],
                       "columns":frame["columns"],"expected":HOLDOUT,"actual":frame["rows"]}}
    code=json.loads((scenes/"csv.json").read_text())["checks"]["generation"]["code"]
    def rows(n):
        buf=io.StringIO()
        writer=csv.writer(buf,lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows((f"{i:05}","2026-12-03","1.25","复核") for i in range(n))
        return buf.getvalue()
    source=rows(50000)
    status,preview=call("POST","/parse/run",{"text":source,"code":code,"limit":1})
    assert status==200 and preview["row_count"]==50000 and not preview["truncated"]
    checks["at_limit"]={"input_rows":50000,"parsed_rows":preview["row_count"],"previewed":preview["previewed"],"truncated":False}
    source=rows(50001)
    status,preview=call("POST","/parse/run",{"text":source,"code":code,"limit":1})
    assert status==200 and preview["truncated"]
    # 真实有限任务。在 1 秒预算下计算每个批号在清单中出现的次数。
    qc_code="def parse(text):\n    lots=text.splitlines()\n    return {'columns':['lot','count'],'rows':[[lot,lots.count(lot)] for lot in lots]}"
    cases=[("truncated",{"text":source,"code":code},"parse.full_result_truncated"),
           ("timeout",{"text":"\n".join(f"{i:06}" for i in range(25000)),"code":qc_code,"timeout_ms":1000},"parse.timeout")]
    for name,body,reason in cases:
        table=f"qc_{name}_{run}"
        def exists():
            sql=f"SELECT to_regclass('field_bench.{table}') IS NOT NULL"
            return subprocess.check_output(["docker","exec","zhizhi-field-pg-1","psql","-U","postgres","-d","postgres","-XAtc",sql],text=True).strip()=="t"
        assert not exists()
        responses={}
        for action,route,extra in [("export","/parse/export",{"output_format":"json"}),
                ("load",f"/datasources/{dst['id']}/parse/load",{"table":table,"schema_name":"field_bench","create":True})]:
            status,r=call("POST",route,{**body,**extra})
            assert status==422 and r["error"]["code"]==reason,(name,action,status,r.get("error"))
            responses[action]={"http":status,"error":r["error"]["code"],"message":r["error"]["message"]}
        assert not exists()
        checks[name]={"table":"field_bench."+table,"input_sha256":digest(body["text"].encode()),"code_sha256":digest(body["code"].encode()),
                      "target_absent_before":True,"target_absent_after":True,**responses}
    return {"run":run,"checks":checks}


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("base");ap.add_argument("scenes",type=Path);ap.add_argument("output",type=Path)
    args=ap.parse_args()
    args.output.write_text(json.dumps(verify(args.base,args.scenes),ensure_ascii=False,indent=2)+"\n")
