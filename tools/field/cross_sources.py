"""纸板来料三库视图与质检图的独立真值。所有关系库写入仅限本次新建的评测表。"""
import argparse
import json
import re
import secrets
import subprocess
from collections import defaultdict
from pathlib import Path
from neo4j import GraphDatabase
from check_model_db import query
from bench import client

CODES = ["eam", "wms", "lims_ddl"]
COLUMNS = ["line_code", "received_qty", "score"]


def tables(run):
    if not re.fullmatch("[0-9a-f]{8}", run):
        raise ValueError("评测运行编号不合法")
    return [f"qc_{kind}_{run}" for kind in ("lots", "receipts", "checks")]


def expected(run):
    records = [dict(query(code, [f'SELECT "batch_no","{col}" FROM "{table}"'.replace('"', '`')
                                 if code == "wms" else f'SELECT "batch_no","{col}" FROM "{table}"']))
               for code, col, table in zip(CODES, COLUMNS, tables(run))]
    lots, receipts, scores = records
    result = defaultdict(int)
    for batch in lots.keys() & receipts.keys() & scores.keys():
        if int(scores[batch]) >= 90:
            result[lots[batch]] += int(receipts[batch])
    return {"source_rows": records, "result": sorted([k, v] for k, v in result.items())}


def graph_truth():
    secret = subprocess.check_output(["docker","exec","zhizhi-field-graph-neo-1","printenv","NEO4J_AUTH"],
                                     text=True).strip().split("/",1)[1]
    with GraphDatabase.driver("bolt://127.0.0.1:57689", auth=("neo4j",secret)) as db, db.session() as s:
        # 读取完整有向边表，以每个站点的批次集合为三颗独立星形分量的人工分群标准。
        edges = s.run("MATCH (b:InspectionBatch)-[r:INSPECTED_AT]->(w:Workstation) "
                      "RETURN b.name AS batch, w.name AS station, elementId(b) AS source, elementId(w) AS target, elementId(r) AS edge").data()
        groups = defaultdict(list)
        for e in edges:
            groups[e["station"]].append(e["batch"])
        counts = s.run("CALL { MATCH (n) RETURN count(n) AS nodes } MATCH ()-[r]->() RETURN nodes,count(r) AS edges").single().data()
        lengths = [s.run("MATCH (a:InspectionBatch {id:1}),(b:InspectionBatch {id:$id}) "
                         "OPTIONAL MATCH p=shortestPath((a)-[*..10]-(b)) RETURN length(p)",id=i).single()[0] for i in (4,2)]
        assert counts == {"nodes":33,"edges":30} and lengths == [2,None] and len(edges)==30
        return {"counts":counts, "edges":edges, "components":{k:sorted([k,*v]) for k,v in groups.items()}, "shortest":lengths}


def prepare(base):
    run = secrets.token_hex(4)
    names = tables(run)
    values = [["A","A","B","C"],[4,3,2,20],[95,88,91,98]]
    batches = [["0007","0021","0083","0199"],["0007","0021","0083","0222"],["0007","0021","0083","0199"]]
    call=client(base)
    ids={d["code"]:d["id"] for d in call("GET","/datasources")["items"]}
    for code,col,table,rows,lots in zip(CODES,COLUMNS,names,values,batches):
        q = '`' if code=="wms" else '"'
        typ = "VARCHAR(8)" if code=="eam" else "INTEGER"
        sql = [f"CREATE TABLE {q}{table}{q} ({q}batch_no{q} VARCHAR(16) PRIMARY KEY, {q}{col}{q} {typ} NOT NULL)"]
        for lot,value in zip(lots,rows):
            literal = f"'{value}'" if isinstance(value,str) else str(value)
            sql.append(f"INSERT INTO {q}{table}{q} VALUES ('{lot}',{literal})")
        query(code, [*sql,"COMMIT"])
        scan = call("POST",f"/datasources/{ids[code]}/introspect?wait=true")
        assert scan.get("status") != "failed"
    sql = (f"SELECT a.line_code, SUM(b.received_qty) AS eligible_qty\n"
           f"FROM eam.public.{names[0]} a\nJOIN wms.zz.{names[1]} b ON b.batch_no=a.batch_no\n"
           f'JOIN lims_ddl."SYSDBA".{names[2]} c ON c.batch_no=a.batch_no\n'
           f"WHERE c.score >= 90\nGROUP BY a.line_code ORDER BY a.line_code")
    baseline = expected(run)
    assert baseline["result"]==[["A",4],["B",2]]
    return {"run":run,"tables":names,"sql":sql,"baseline":baseline,"graph":graph_truth()}


def change(run, restore):
    table=tables(run)[1]
    old,new=(6,4) if restore else (4,6)
    query("wms",[f"UPDATE `{table}` SET received_qty={new} WHERE batch_no='0007' AND received_qty={old}", "COMMIT"])
    out=expected(run)
    assert out["result"] == [["A",new],["B",2]]
    return out


if __name__ == "__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("op", choices=["prepare","changed","restore","read"])
    ap.add_argument("target",help="prepare 时为 Core 地址，其余操作为运行编号")
    ap.add_argument("--out",type=Path)
    args=ap.parse_args()
    obj=(prepare(args.target) if args.op=="prepare" else expected(args.target) if args.op=="read"
         else change(args.target,args.op=="restore"))
    data=json.dumps(obj,ensure_ascii=False,indent=2)
    if args.out:args.out.write_text(data+"\n")
    else:print(data)
