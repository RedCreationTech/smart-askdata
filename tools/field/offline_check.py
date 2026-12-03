"""Read the installed assistant's outputs through the product, then verify using a separate psql process."""
import hashlib
import json
import re
import secrets
from pathlib import Path
from urllib.request import Request, urlopen
import os

from bench import client
from prepare import query

MODEL = "qwen2.5-coder-3b-field"

def check(base, out):
    req=Request("http://127.0.0.1:19111/v1/models")
    if os.environ.get("ASKDATA_LLM_API_KEY"):req.add_header("Authorization","Bearer "+os.environ["ASKDATA_LLM_API_KEY"])
    with urlopen(req, timeout=10) as response:
        ids = [m["id"] for m in json.load(response)["data"]]
    assert MODEL in ids, ids
    call=client(base)
    sid=next(s["id"] for s in call("GET","/datasources")["items"] if s["code"]=="sprint_volume")
    samples=json.loads((out/"assistant.json").read_text(encoding="utf-8"))["samples"]
    assert len(samples)==2 and samples[0]["columns"]!=samples[1]["columns"]
    run=secrets.token_hex(5)
    evidence={"model":MODEL,"endpoint":"http://127.0.0.1:19111/v1","samples":[]}
    for i,sample in enumerate(samples):
        table=f"plugin_{run}_{i}"
        code=(out/sample["code_file"]).read_text(encoding="utf-8")
        assert hashlib.sha256(code.encode()).hexdigest()==sample["code_sha256"]
        load=call("POST",f"/datasources/{sid}/parse/load",{"text":sample["text"],"file_name":"sample.txt",
                  "code":code,"schema_name":"field_bench","table":table,"create":True})
        columns=load["columns"]
        assert all(re.fullmatch("[a-z_][a-z0-9_]*",col) for col in columns)
        assert load["parse"]["mode"]=="sandbox" and load["inserted"]==len(sample["rows"])
        sql=f'SELECT json_agg(json_build_array("{columns[0]}"::text,"{columns[1]}"::text) ORDER BY "{columns[0]}") FROM field_bench.{table}'
        actual=json.loads(query(sql))
        assert actual==sample["rows"],(actual,sample["rows"])
        evidence["samples"].append({"table":table,"columns":columns,"actual":actual,"sql":sql,"mode":load["parse"]["mode"]})
    table="local_model_"+run
    route=f"/datasources/{sid}/ddl/"
    draft=call("POST",route+"draft",{"table":table,"schema_name":"field_bench",
        "intent":"建一张检验批次数量表，只要两个字段。batch_id 是唯一主键，类型为字符串 varchar(20)，保留字母与前导零。qty 是必填整数 int，不要其他字段。"})
    assert draft["meta"]["source"]=="intent" and draft["meta"]["model"]==MODEL
    assert set(c["name"] for c in draft["ir"]["columns"])=={"batch_id","qty"}
    call("POST",route+"apply",{"ir":draft["ir"],"dry_run":True})
    applied=call("POST",route+"apply",{"ir":draft["ir"],"dry_run":False,"confirm":True})
    assert applied["readback"]["ok"] and applied["executed"]>=1
    sql=f"""SELECT json_object_agg(column_name,json_build_array(data_type,character_maximum_length,is_nullable))
    FROM information_schema.columns WHERE table_schema='field_bench' AND table_name='{table}'"""
    cols=json.loads(query(sql))
    assert cols["batch_id"]==["character varying",20,"NO"] and cols["qty"]==["integer",None,"NO"],cols
    pk=query(f"""SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid=i.indrelid
             AND a.attnum=ANY(i.indkey) WHERE i.indisprimary AND i.indrelid='field_bench.{table}'::regclass""")
    assert pk=="batch_id"
    evidence.update(table=table,ddl=draft["ddl"],model_receipt=draft["meta"],schema_readback=cols,pk=pk,passed=True)
    (out/"F21-F22.json").write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding="utf-8")
    print("两次助手生成、沙箱入库、自然语言建表及独立 SQL 通过",table,flush=True)

if __name__=="__main__":
    import sys
    check(sys.argv[1],Path(sys.argv[2]))
