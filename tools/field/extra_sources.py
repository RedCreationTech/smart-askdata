"""Prepare optional x64 source instances, synthetic catalog fixtures and a three-engine view input."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess as sp
import sys
import time

def specs():
    password=os.environ["FIELD_EXTRA_PASSWORD"]
    configs=[
        ("eam","设备与能源台账 (PostgreSQL)","postgresql",56432,"postgres","postgres",os.environ["PERF_PG_PASSWORD"]),
        ("wms","仓储物流 (MySQL)","mysql",58406,"zz","field_user",password),
        ("lims_ddl","检验实验室·建表账号 (达梦)","dameng",58436,"SYSDBA","SYSDBA",password),
        ("srm","供应商管理 (金仓)","kingbase",58421,"TEST","SYSTEM",password)]
    return {code:{"name":name,"type":kind,"conn":dict(host="127.0.0.1",port=port,database=db,user=user),
                  "password":pwd} for code,name,kind,port,db,user,pwd in configs}

def prepare(root, base):
    from bench import client
    from access_sources import relational, VERSIONS
    from check_model_db import query
    from cross_sources import prepare as federation, expected, graph_truth
    call=client(base)
    state=root/"run/extra-truth.json"
    folder=root/"offline/databases"
    images=json.loads((folder/"images.json").read_text(encoding="utf-8"))
    for db in ("mysql","kingbase","dm8"):
        tag="field-extra-"+db+":x64"
        tar=folder/(db+".tar")
        if not tar.exists():raise FileNotFoundError("将配套的五库数据源 ZIP 解压到与主包相同的位置")
        if "sha256" in images[db]:
            with tar.open("rb") as stream:
                if hashlib.file_digest(stream,"sha256").hexdigest()!=images[db]["sha256"]:
                    raise ValueError("数据源镜像损坏 "+db)
        from field_images import ensure_image
        ensure_image(tar,tag)
    sp.run(["docker","compose","-f",str(root/"tools/extra-sources.yml"),"up","-d","--pull","never"],check=True)
    existing={s["code"]:s for s in call("GET","/datasources")["items"]}
    for code,cfg in specs().items():
        for i in range(80):
            try:
                query(code,[VERSIONS[code]])
                break
            except RuntimeError:
                if i==79:raise
                time.sleep(2)
        if code not in existing:
            call("POST","/datasources",{"code":code,**cfg})
        elif existing[code]["conn"]!=cfg["conn"]:
            raise ValueError("已有同编码数据源指向其他实例 "+code)
    saved=json.loads(state.read_text(encoding="utf-8")) if state.exists() else {}
    run=saved.get("run") or secrets.token_hex(4)
    data={code:relational(code,run,not saved) for code in specs()}
    fed=saved["federation"] if saved else federation(base)
    assert expected(fed["run"])==fed["baseline"]
    ids={s["code"]:s["id"] for s in call("GET","/datasources")["items"]}
    for code in specs():
        scan=call("POST",f"/datasources/{ids[code]}/introspect?wait=true")
        if scan.get("status")=="failed":raise RuntimeError(code+" 采集失败")
    preview=call("POST","/federation/preview",{"sql":fed["sql"],"sources":["eam","wms","lims_ddl"],"limit":10})
    assert preview["rows"]==fed["baseline"]["result"]
    report={"view_readback":preview["rows"],"run":run,"relations":data,"federation":fed,"graph":graph_truth()}
    tmp=state.with_suffix(".tmp")
    tmp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    tmp.replace(state)
    print("五库已就绪，真值及三库联查 SQL",state,flush=True)

if __name__=="__main__":
    root=Path(__file__).resolve().parents[1]
    os.environ.update(json.loads((root/"run/local.json").read_text(encoding="utf-8")))
    secret=root/"run/extra-password"
    if not secret.exists():
        with secret.open("x",encoding="ascii") as f:f.write("Qq5"+secrets.token_hex(9))
    os.environ.update(FIELD_APP_PASSWORD="demo123",FIELD_EXTRA_LAB=str(root),FIELD_EXTRA_PASSWORD=secret.read_text(encoding="ascii"))
    os.environ["PATH"]=str(Path(os.environ["ProgramFiles"])/"Docker/Docker/resources/bin")+os.pathsep+os.environ["PATH"]
    prepare(root,"http://127.0.0.1:13111")
