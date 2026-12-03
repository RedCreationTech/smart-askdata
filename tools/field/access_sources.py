"""为五库接入验收准备纸板质检表，并绕过应用直接读取各库目录与样本。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import secrets
from neo4j import GraphDatabase
from check_model_db import JDBC, query, specs

CODES = ["eam", "wms", "lims_ddl", "srm", "kg"]
VERSIONS = {"eam":"SELECT version()", "wms":"SELECT VERSION(),@@version_comment",
            "srm":"SELECT version()", "lims_ddl":"SELECT BANNER FROM V$VERSION"}


def connection(code):
    if code != "kg":
        return specs()[code]
    spec = specs()["trace"]
    return {**spec, "conn":{**spec["conn"],"database":"neo4j"}}


def catalogue(code, table, schema):
    if code == "lims_ddl":
        return [
            f"SELECT t.COLUMN_NAME,t.DATA_TYPE,t.DATA_LENGTH,t.NULLABLE,c.COMMENTS FROM ALL_TAB_COLUMNS t JOIN ALL_COL_COMMENTS c ON t.OWNER=c.OWNER AND t.TABLE_NAME=c.TABLE_NAME AND t.COLUMN_NAME=c.COLUMN_NAME WHERE t.OWNER='{schema}' AND t.TABLE_NAME='{table}' ORDER BY t.COLUMN_ID",
            f"SELECT comments FROM all_tab_comments WHERE owner='{schema}' AND table_name='{table}'",
            f"SELECT col.column_name FROM all_constraints c JOIN all_cons_columns col ON c.owner=col.owner AND c.constraint_name=col.constraint_name WHERE c.owner='{schema}' AND c.table_name='{table}' AND c.constraint_type='P' ORDER BY col.position",
            f"SELECT a.column_name,b.owner,b.table_name,b.column_name FROM all_constraints c JOIN all_cons_columns a ON c.owner=a.owner AND c.constraint_name=a.constraint_name JOIN all_cons_columns b ON c.r_owner=b.owner AND c.r_constraint_name=b.constraint_name AND a.position=b.position WHERE c.owner='{schema}' AND c.table_name='{table}' AND c.constraint_type='R'"]
    cond = f"table_schema='{schema}' AND table_name='{table}'"
    fields = f"SELECT column_name,data_type,character_maximum_length,is_nullable,COLUMN_COMMENT FROM information_schema.columns WHERE {cond} ORDER BY ordinal_position"
    if code == "wms":
        title = f"SELECT table_comment FROM information_schema.tables WHERE {cond}"
        fk = f"SELECT column_name,referenced_table_schema,referenced_table_name,referenced_column_name FROM information_schema.key_column_usage WHERE {cond} AND referenced_table_name IS NOT NULL"
    else:
        catalog = "sys" if code == "srm" else "pg"
        rel = f"FROM {catalog}_catalog.{catalog}_class c JOIN {catalog}_catalog.{catalog}_namespace n ON n.oid=c.relnamespace WHERE c.relname='{table}' AND n.nspname='{schema}'"
        title = f"SELECT obj_description(c.oid,'{catalog}_class') {rel}"
        fields = fields.replace("COLUMN_COMMENT",f"(SELECT col_description(c.oid,CAST(ordinal_position AS integer)) {rel})")
        fk = f"SELECT k.column_name,u.table_schema,u.table_name,u.column_name FROM information_schema.referential_constraints r JOIN information_schema.key_column_usage k ON k.constraint_schema=r.constraint_schema AND k.constraint_name=r.constraint_name JOIN information_schema.key_column_usage u ON u.constraint_schema=r.unique_constraint_schema AND u.constraint_name=r.unique_constraint_name AND u.ordinal_position=k.position_in_unique_constraint WHERE k.table_schema='{schema}' AND k.table_name='{table}'"
    pk = f"SELECT k.column_name FROM information_schema.key_column_usage k JOIN information_schema.table_constraints c ON k.constraint_name=c.constraint_name AND k.table_schema=c.table_schema AND k.table_name=c.table_name WHERE k.table_schema='{schema}' AND k.table_name='{table}' AND c.constraint_type='PRIMARY KEY' ORDER BY k.ordinal_position"
    return [fields, title, pk, fk]


def relational(code, run, create):
    table, parent = "qc_sheet_"+run, "qc_station_"+run
    keyless = "qc_notes_"+run
    schema = JDBC[code][2]
    quote = "`" if code == "wms" else '"'
    q = lambda n: quote+n+quote
    cols = ["lot","piece","station_id","note","__i"]
    lot, piece, station, note, source = map(q, cols)
    inferred_col = "qc_"+run+"_id"
    lookup = "qc_lookup_"+run
    if create:
        note_comment = " COMMENT '质检备注'" if code == "wms" else ""
        table_comment = " COMMENT='纸板质检记录'" if code == "wms" else ""
        ddl = [f"CREATE TABLE {q(parent)} ({q('id')} INTEGER PRIMARY KEY)",
               f"CREATE TABLE {q(table)} ({lot} VARCHAR(12) NOT NULL,{piece} INTEGER NOT NULL,{station} INTEGER NOT NULL,{note} VARCHAR(48){note_comment},{source} VARCHAR(16) NOT NULL,PRIMARY KEY ({lot},{piece}),FOREIGN KEY ({station}) REFERENCES {q(parent)} ({q('id')})){table_comment}",
               f"INSERT INTO {q(parent)} VALUES (1)"]
        if code != "wms":
            ddl += [f"COMMENT ON TABLE {q(table)} IS '纸板质检记录'",f"COMMENT ON COLUMN {q(table)}.{note} IS '质检备注'"]
        for i in reversed(range(23)):
            value = ["NULL","'∅'","''","'甲线复检'","'NULL'"][i%5]
            ddl.append(f"INSERT INTO {q(table)} VALUES ('{i//2+1:04}',{i%2+1},1,{value},'QC-{i+1:04}')")
        if code == "eam":
            ddl += [f"CREATE TABLE {q(lookup)} ({q(inferred_col)} INTEGER PRIMARY KEY)",
                    f"INSERT INTO {q(lookup)} VALUES (1)",
                    f"CREATE TABLE {q(keyless)} ({q(inferred_col)} INTEGER,{note} VARCHAR(48))",
                    f"INSERT INTO {q(keyless)} VALUES (1,'待补批号')"]
        query(code,[*ddl,"COMMIT"])
    # 固定列数和结果集长度，每条 SELECT 的结果进入不同的对照区。
    queries = [f"SELECT {','.join(map(q,cols))} FROM {q(table)} ORDER BY {lot},{piece}",*catalogue(code,table,schema)]
    records = query(code, queries, typed_nulls=True)
    assert len(records)==32, (code,len(records),records[23:])
    rows = [[a,int(b),int(c),d,e] for a,b,c,d,e in records[:23]]
    fields,title,pk,fk=records[23:28],records[28][0],[r[0] for r in records[29:31]],records[31]
    assert [f[0] for f in fields]==cols and pk==cols[:2] and title=="纸板质检记录"
    assert fields[3][4]=="质检备注" and fk==["station_id",schema,parent,"id"]
    inferred = None
    if code == "eam":
        pk_sql,fk_sql = catalogue(code,keyless,schema)[2:]
        assert not query(code,[pk_sql,fk_sql])
        inferred = {"column":inferred_col,"target":f"{schema}.{lookup}.{inferred_col}","declared_keys":[]}
    return {"inferred":inferred,"code":code,"schema":schema,"table":table,"keyless":keyless if code=="eam" else None,"columns":cols,
            "catalog_fields":fields,"primary_key":pk,"foreign_key":fk,"comment":title,"sorted_rows":rows,
            "server":query(code,[VERSIONS[code]])}


def graph(run, create):
    cfg=connection("kg")
    host,port=cfg["conn"]["host"],cfg["conn"]["port"]
    lot,station,checked = "QcLot_"+run,"QcStation_"+run,"QC_CHECKED_"+run
    with GraphDatabase.driver(f"bolt://{host}:{port}",auth=(cfg["conn"]["user"],cfg["password"])) as db, db.session(database="neo4j") as s:
        if create:
            s.run(f"UNWIND range(1,30) AS i MERGE (b:{lot} {{id:i}}) SET b.name='质检批次 '+toString(i) "
                  f"MERGE (w:{station} {{id:i%3}}) SET w.name='检查站 '+toString(i%3) "
                  f"MERGE (b)-[r:{checked}]->(w) SET r.score=80+i%20,r.inspector='质检员'+toString(i%3)").consume()
        version=s.run("CALL dbms.components() YIELD name,versions,edition RETURN name,versions[0] AS version,edition").single().data()
        nodes=s.run(f"MATCH (n:{lot}) RETURN elementId(n) AS node_id, labels(n) AS labels, n.name AS name,n.id AS id ORDER BY node_id").data()
        edges=s.run(f"MATCH (a:{lot})-[r:{checked}]->(b:{station}) RETURN elementId(r) AS rel_id,elementId(a) AS start_id,elementId(b) AS end_id,labels(a)[0] AS start_label,labels(b)[0] AS end_label,r.score AS score,r.inspector AS inspector ORDER BY rel_id").data()
        labels={x["label"] for x in s.run("CALL db.labels()")}
        types={x["relationshipType"] for x in s.run("CALL db.relationshipTypes()")}
        assert len(nodes)==len(edges)==30 and {lot,station}<=labels and checked in types
        return {"code":"kg","server":version,"nodes":nodes,"edges":edges,
                "lot_label":lot,"station_label":station,"relationship":checked}


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    parser.add_argument("--reuse",help="独立重读已有评测表")
    args=parser.parse_args()
    run=args.reuse or secrets.token_hex(4)
    assert re.fullmatch("[a-f0-9]{8}",run)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(lambda c:relational(c,run,not args.reuse),CODES[:4]))
    results.append(graph(run,not args.reuse))
    args.output.write_text(json.dumps({"run":run,"sources":{x["code"]:x for x in results}},ensure_ascii=False,indent=2))
