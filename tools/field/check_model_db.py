"""现场赛建模的独立数据库探针。直接连接五个隔离靶库，按人工预期核验，探针写入均回滚。"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "local"))
if os.environ.get('FIELD_EXTRA_LAB'):
    from extra_sources import specs
else:
    from seed_sources import specs

# Dependencies already used by the local lab. The JDBC connections bypass both product services.
JDBC = {
    "eam": ("org.postgresql.Driver", "org/postgresql/postgresql/42.7.5/*.jar", "public"),
    "srm": ("org.postgresql.Driver", "org/postgresql/postgresql/42.7.5/*.jar", "PUBLIC"),
    "wms": ("com.mysql.cj.jdbc.Driver", "com/mysql/mysql-connector-j/8.3.0/*.jar", "zz"),
    "lims_ddl": ("dm.jdbc.driver.DmDriver", "com/dameng/DmJdbcDriver18/*/*.jar", "SYSDBA"),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def query(code, statements, *, typed_nulls=False):
    spec = specs()[code]
    c = spec["conn"]
    driver, pattern, _ = JDBC[code]
    family = {"wms": "mysql", "lims_ddl": "dm"}.get(code, "postgresql")
    url = f"jdbc:{family}://{c['host']}:{c['port']}"
    if family != "dm":
        url += "/" + c["database"]
    if family == "mysql":
        url += "?allowPublicKeyRetrieval=true&useSSL=false"
    if os.environ.get("FIELD_EXTRA_LAB"):
        kit=Path(os.environ["FIELD_EXTRA_LAB"])
        java=str(kit/"jre/bin/java.exe") if os.name=="nt" else "java"
        launch=[java,"-Dfile.encoding=UTF-8","-Dstdout.encoding=UTF-8","-cp",
                os.pathsep.join(map(str,[kit/"tools/jdbc",kit/"tools/jdbc/*",kit/"askdata-standalone.jar"])),"ModelJdbcProbe"]
    else:
        jar=next((Path.home()/".m2/repository").glob(pattern))
        launch=["java","-cp",str(jar),str(HERE/"ModelJdbcProbe.java")]
    proc = subprocess.run([*launch,
                           driver, url, c["user"], *(["encoded"] if typed_nulls else [])], input="\n".join(statements) + "\n",
                          text=True, encoding='utf-8',errors='replace',capture_output=True, timeout=60,
                          env={**os.environ, "FIELD_PROBE_SECRET": spec["password"]})
    if proc.returncode:
        raise RuntimeError("独立 JDBC 核验失败 " + proc.stderr.splitlines()[0][:220])
    rows = [row.split("\t") for row in proc.stdout.splitlines()]
    if typed_nulls:
        return [[None if cell == "N" else base64.b64decode(cell[1:]).decode() for cell in row] for row in rows]
    return rows


def relational(code, table, mode):
    schema = JDBC[code][2]
    if code == "lims_ddl":
        fields = (f"SELECT COLUMN_NAME,DATA_TYPE,DATA_LENGTH,DATA_PRECISION,DATA_SCALE,NULLABLE "
                  f"FROM ALL_TAB_COLUMNS WHERE OWNER='{schema}' AND TABLE_NAME='{table}' ORDER BY COLUMN_ID")
        keys = (f"SELECT cc.COLUMN_NAME FROM ALL_CONSTRAINTS c JOIN ALL_CONS_COLUMNS cc "
                f"ON cc.OWNER=c.OWNER AND cc.CONSTRAINT_NAME=c.CONSTRAINT_NAME "
                f"WHERE c.OWNER='{schema}' AND c.TABLE_NAME='{table}' AND c.CONSTRAINT_TYPE='P'")
    else:
        fields = (f"SELECT column_name,data_type,character_maximum_length,numeric_precision,numeric_scale,is_nullable "
                  f"FROM information_schema.columns WHERE table_schema='{schema}' AND table_name='{table}' ORDER BY ordinal_position")
        keys = (f"SELECT k.column_name FROM information_schema.table_constraints t JOIN information_schema.key_column_usage k "
                f"ON t.constraint_schema=k.constraint_schema AND t.constraint_name=k.constraint_name "
                f"AND t.table_schema=k.table_schema AND t.table_name=k.table_name WHERE t.table_schema='{schema}' "
                f"AND t.table_name='{table}' AND t.constraint_type='PRIMARY KEY'")
    rows = query(code, [fields, keys])
    cols = {row[0]: row[1:] for row in rows if len(row) == 6}
    pks = [row[0] for row in rows if len(row) == 1]
    sample = mode != "intent"
    expected = (["batch_id"] if sample else []) + ["batch_no", "inspected_on", "fee"]
    require(set(cols) == set(expected), f"{code} 库内实际字段 {list(cols)}")
    pk = "batch_id" if sample else "batch_no"
    require(pks == [pk], f"{code} 实际主键 {pks}")
    observed = {}
    for name in expected:
        typ, length, precision, scale, null = cols[name]
        nullable = null.lower() in ("y", "yes")
        typ = typ.lower()
        require(nullable == (name == "fee"), f"{code} {name} 空值约束 {null}")
        if name == "fee":
            require(typ in ("numeric", "decimal", "number", "dec") and (int(precision), int(scale)) == (9, 4),
                    f"{code} 金额实际 {cols[name]}")
            typ += f"({precision},{scale})"
        if name == "batch_no":
            require(typ in ("varchar", "varchar2", "character varying") and int(length) == (48 if code == "srm" else 16),
                    f"{code} 批号实际 {cols[name]}")
            typ += f"({length})"
        if name == "inspected_on":
            require(typ == "date", f"{code} 检验日期实际 {typ}")
        if name == "batch_id":
            require(typ in ("int", "integer", "int4"), f"{code} 记录主键实际 {typ}")
        observed[name] = {"type": typ, "nullable": nullable, "pk": name in pks}

    quote = "`" if code == "wms" else '"'
    target = f"{quote}{schema}{quote}.{quote}{table}{quote}"
    names = ",".join(quote + c + quote for c in expected)
    batches = [("0007", "2026-12-01", "123.4500"), ("0021", "2026-12-02", None), ("0830", "2026-12-03", "0.0750")]
    inserts = [f"INSERT INTO {target} ({names}) VALUES ({str(i)+',' if sample else ''}'{lot}','{day}',{amount or 'NULL'})"
               for i, (lot, day, amount) in enumerate(batches, 1)]
    projected = ",".join(quote + c + quote for c in ["batch_no", "inspected_on", "fee"])
    count = f"SELECT COUNT(*) FROM {target}"
    output = query(code, [count, *inserts, f"SELECT {projected} FROM {target} ORDER BY {quote}batch_no{quote}"])
    require(output[0] == ["0"], "探针限定新建空表")
    require(len(output[1:]) == len(batches), "事务回读行数不符")
    for actual, (lot, day, amount) in zip(output[1:], batches):
        require(actual[0] == lot and actual[1][:10] == day and
                (actual[2] == "NULL" if amount is None else Decimal(actual[2]) == Decimal(amount)),
                f"{code} 逐值核验差异 {actual}")
    require(query(code, [count]) == [["0"]], "探针事务回滚后仍有数据")
    return {"connection": "独立 JDBC", "schema": schema, "table": table, "columns": observed,
            "primary_key": pks, "transaction_rows": output[1:], "rows_after_rollback": 0}


def graph(table, rel):
    from neo4j import GraphDatabase
    from neo4j.exceptions import ConstraintError
    spec = specs()["trace"]
    c = spec["conn"]
    with GraphDatabase.driver(f"bolt://{c['host']}:{c['port']}", auth=(c["user"], spec["password"])) as db:
        with db.session(database="neo4j") as s:
            def catalogs(catalog, name):
                return s.run(f"SHOW {catalog} YIELD name,type,entityType,labelsOrTypes,properties "
                             "WHERE name=$name RETURN *", name=name).data()
            constraints = catalogs("CONSTRAINTS", "uq_" + table + "_batch_no")
            indexes = catalogs("INDEXES", f"idx_rel_{rel}_score")
            for rows, want in [(constraints, ("UNIQUENESS", "NODE", [table], ["batch_no"])),
                               (indexes, ("RANGE", "RELATIONSHIP", [rel], ["score"]))]:
                require(len(rows) == 1 and tuple(rows[0][k] for k in ("type","entityType","labelsOrTypes","properties")) == want,
                        "图库 schema 定义不匹配 " + str(rows))
            with s.begin_transaction() as tx:
                tx.run(f"CREATE (b:{table} {{batch_no:'0007'}})-[:{rel} {{score:97}}]->(:QcStation {{code:'A1'}})").consume()
                row = tx.run(f"MATCH (b:{table})-[r:{rel}]->(s:QcStation) RETURN b.batch_no AS batch,s.code AS station,r.score AS score").single().data()
                require(row == {"batch":"0007","station":"A1","score":97}, "图关系或属性回读不符")
                tx.rollback()
            failure = None
            try:
                with s.begin_transaction() as tx:
                    tx.run(f"CREATE (:{table} {{batch_no:'0007'}}), (:{table} {{batch_no:'0007'}})").consume()
                    tx.rollback()
            except ConstraintError as err:
                failure = err.code
            require(failure == "Neo.ClientError.Schema.ConstraintValidationFailed", f"重复批号未得到唯一约束拒绝 {failure}")
            require(s.run(f"MATCH (b:{table}) RETURN count(b)").single()[0] == 0, "图探针事务残留")
    return {"connection": "独立 Bolt", "constraints": constraints, "relationship_indexes": indexes,
            "relationship_readback": row, "duplicate_error": failure, "nodes_after_rollback": 0}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("code", choices=[*JDBC, "trace"])
    ap.add_argument("mode", choices=["intent","csv","json","graph"])
    ap.add_argument("table")
    ap.add_argument("--relationship")
    args = ap.parse_args()
    require(re.fullmatch(r"qc_[a-z0-9_]{4,40}", args.table), "仅核验本轮隔离表")
    if args.code == "trace":
        require(args.relationship and re.fullmatch(r"QC_AT_[A-Z0-9_]{4,30}", args.relationship), "关系类型不符")
        evidence = graph(args.table, args.relationship)
    else:
        evidence = relational(args.code, args.table, args.mode)
    print(json.dumps(evidence, ensure_ascii=False))
