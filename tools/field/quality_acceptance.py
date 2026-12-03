"""在独立评测库冻结两张输入表，从页面执行治理，并以 PostgreSQL 直连独立复算。"""
import argparse
import json
from pathlib import Path
import re
import subprocess
from datetime import datetime

from bench import client
from prepare import PSQL

HERE = Path(__file__).resolve().parent
LARGE = "volume_20m"
EXPECTED = {
    "quality_rejected": [5, 6, 7, 8, 10], "dedup_rejected": [1, 2, 12],
    "outputs": [[3, "BX-007", 1.25], [4, "0008", 0.95], [9, "A-11", 1.1],
                [11, "0009", 2.0], [13, "009", 1.9]],
}
COLUMNS = ["sample_id", "batch_raw", "revision", "score", "thickness_um", "station"]
BIG_COLS = ["record_id", "site_id", "amount_cent", "quality_flag"]


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def sql_json(sql):
    return json.loads(subprocess.check_output(PSQL + ["-c", sql], text=True))


def prepare(base, scenes):
    run = datetime.now().strftime("%Y%m%d%H%M%S")
    table = "carton_qc_" + run
    script = HERE / "fixtures/纸箱质检/质检修订样本.sql"
    subprocess.run(PSQL + ["-v", f"table={table}"], input=script.read_text(), text=True, check=True)
    call = client(base)
    sid = next(x["id"] for x in call("GET", "/datasources")["items"] if x["code"] == "sprint_volume")
    scan = call("POST", f"/datasources/{sid}/introspect?wait=true")
    assert scan.get("status") != "failed", scan.get("error")
    names = {t["table_name"] for t in call("GET", f"/datasources/{sid}/tables")["items"] if t["schema_name"] == "field_bench"}
    assert {table, LARGE} <= names
    save(scenes / "fixture.json", {"run": run, "table": table, "large": LARGE, "expected": EXPECTED})


def distribution(rel, col):
    # 先做完整频数表，再从频数表还原总体、空值、去重和分布，与产品多条聚合独立。
    return f"""WITH freq AS MATERIALIZED (
      SELECT {col} AS v, count(*) AS n FROM {rel} GROUP BY 1
    ), ranked AS (SELECT v,n FROM freq WHERE v IS NOT NULL ORDER BY n DESC,v LIMIT 5)
    SELECT json_build_object('rows',sum(n),'null_count',coalesce(sum(n) FILTER (WHERE v IS NULL),0),
      'distinct_count',count(v),'min',min(v),'max',max(v),'top_values',
      (SELECT coalesce(json_agg(json_build_object('value',v,'count',n) ORDER BY n DESC,v),'[]') FROM ranked))
    FROM freq"""


def verify(scenes, out, fixture, initial):
    table = fixture["table"]
    rel = "field_bench." + table
    def scene(k):
        j = json.loads((scenes / (k + ".json")).read_text())
        assert (j["chapter"], j["run"]) == (k, fixture["run"])
        return j["checks"]
    a, g, p = [scene(k) for k in ("canvas", "govern", "profile")]
    sql = f"""WITH assessed AS (
      SELECT t.*, coalesce(length(btrim(batch_raw))>0 AND score>=60 AND score<=100,false) AS ok,
             upper(btrim(batch_raw)) AS batch_key, thickness_um::numeric * 0.001 AS thickness_mm FROM {rel} t
    ), winners AS (
      SELECT DISTINCT ON (batch_key) sample_id FROM assessed WHERE ok
      ORDER BY batch_key, revision DESC, sample_id DESC
    )
    SELECT json_agg(to_jsonb(a) || jsonb_build_object('winner',w.sample_id IS NOT NULL)
                    ORDER BY a.sample_id) FROM assessed a LEFT JOIN winners w USING (sample_id)"""
    rows = sql_json(sql)
    raw = [{c:r[c] for c in COLUMNS} for r in rows]
    passed = [r for r in rows if r["ok"]]
    winners = [r for r in rows if r["winner"]]
    def derived(r):
        return {c:r[c] for c in [*COLUMNS, "batch_key", "thickness_mm"]}
    def decision(results, reference, flag, columns):
        assert len(results) == len(reference)
        for sample, r in zip(results, reference):
            assert {c:sample[c] for c in columns} == {c:r[c] for c in columns}
            assert sample[g["decision_column"]] == ("保留" if r[flag] else "剔除")
    decision(g["quality"], rows, "ok", COLUMNS)
    decision(g["deduplicate"], passed, "winner", [*COLUMNS, "batch_key", "thickness_mm"])
    assert [derived(r) for r in passed] == g["derive"]
    assert a["saved_run_receipt"]["revision"] == a["pipeline"]["revision"]
    assert a["saved_run_receipt"]["pipeline_id"] == a["pipeline"]["id"]
    assert a["trial"] == a["reopened"] == [derived(r) for r in winners]
    assert EXPECTED["quality_rejected"] == [r["sample_id"] for r in rows if not r["ok"]]
    assert EXPECTED["dedup_rejected"] == [r["sample_id"] for r in passed if not r["winner"]]
    assert EXPECTED["outputs"] == [[r["sample_id"],r["batch_key"],r["thickness_mm"]] for r in winners]
    assert raw == initial
    checks = {}
    statements = [sql, source_sql(rel)]
    for name, cols, total in [(table,COLUMNS,13),(LARGE,BIG_COLS,20_000_000)]:
        got = p[name]
        assert got["scope"] == "full_table" and got["row_count"] == total and got["column_count"] == len(cols)
        assert [c["name"] for c in got["columns"]] == cols
        checks[name] = {}
        for c in got["columns"]:
            query = distribution("field_bench." + name, c["name"])
            statements.append(query)
            truth = sql_json(query)
            assert truth.pop("rows") == total
            truth["null_ratio"] = truth["null_count"] / total
            truth["distinct_ratio"] = truth["distinct_count"] / total
            assert {k:c[k] for k in truth} == truth, (name,c,truth)
            checks[name][c["name"]] = truth
    out.mkdir(parents=True, exist_ok=True)
    (out/"独立核对.sql").write_text(";\n\n".join(statements)+";\n")
    save(out/"数据库核对.json", {"run":fixture["run"],"pipeline":a["pipeline"],"same_input_share_lock":True,
        "raw_before":initial,"raw_after":raw,"rows":rows,"quality_rejected":EXPECTED["quality_rejected"],
        "dedup_rejected":EXPECTED["dedup_rejected"],"output":a["reopened"],"profiles":checks,
        "elapsed_ms":{n:v["elapsed_ms"] for n,v in p.items()}})


def source_sql(rel):
    return f"SELECT json_agg(row_to_json(t) ORDER BY sample_id) FROM {rel} t"


def capture(base, scenes, out):
    fixture = json.loads((scenes/"fixture.json").read_text())
    table = fixture["table"]
    assert re.fullmatch(r"carton_qc_[0-9]{14}", table)
    rel = "field_bench."+table
    # Only the two dedicated benchmark tables. Read access is compatible across independent clients.
    with subprocess.Popen(PSQL+["-q"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as guard:
        try:
            guard.stdin.write(f"BEGIN; SET LOCAL lock_timeout='5s'; LOCK TABLE {rel}, field_bench.{LARGE} IN SHARE MODE; SELECT 'locked';\n")
            guard.stdin.flush()
            assert guard.stdout.readline().strip() == "locked"
            initial = sql_json(source_sql(rel))
            subprocess.run(["node",str(HERE/"record_quality.cjs"),base,str(scenes),"app"],check=True)
            subprocess.run(["node",str(HERE/"record_quality.cjs"),base,str(scenes),"draft",str(out)],check=True)
            verify(scenes,out,fixture,initial)
            assert guard.poll() is None
        finally:
            guard.stdin.close()
    subprocess.run(["node",str(HERE/"record_quality.cjs"),base,str(scenes),"sql",str(out)],check=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("action",choices=["prepare","capture"])
    cli.add_argument("scenes",type=Path)
    cli.add_argument("output",type=Path)
    cli.add_argument("--base",default="http://127.0.0.1:3111")
    args = cli.parse_args()
    args.scenes.mkdir(parents=True,exist_ok=True)
    if args.action == "prepare":
        prepare(args.base,args.scenes.resolve())
    else:
        capture(args.base,args.scenes.resolve(),args.output.resolve())
