"""指标 3-A2/A3/A4：五种真实验收靶库各两份数据样本的生成、执行与回读。"""
import argparse
import csv
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import uuid

from e2e_ddl_nl import dialect_checks, session
from local.seed_sources import specs

CSV_DATA = "batch_id,batch_no,amount,made_at\n1,000123,1234.12345678,2026-02-28\n2,000124,8.00000001,2026-03-01\n"
JSON_DATA = '[{"device_id":1,"serial_no":"00019","temperature":0.0000001,"active":true},' \
            '{"device_id":2,"serial_no":"00020","temperature":1.23456789,"active":false}]'
TARGETS = {"postgresql": "eam", "mysql": "wms", "dameng": "lims_ddl", "kingbase": "srm", "neo4j": "trace"}


def samples():
    parsed = list(csv.reader(io.StringIO(CSV_DATA)))
    objects = json.loads(JSON_DATA)
    columns = list(objects[0])
    return [
        ("csv", {"columns": parsed[0], "rows": parsed[1:]},
         {"batch_id": "integer", "batch_no": "varchar", "amount": "decimal", "made_at": "date"}, "amount"),
        ("json", {"columns": columns, "rows": [[row[c] for c in columns] for row in objects]},
         {"device_id": "integer", "serial_no": "varchar", "temperature": "decimal", "active": "boolean"},
         "temperature"),
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:3110")
    parser.add_argument("--out", required=True)
    parser.add_argument("--execute", action="store_true", help="在五个固定的本地验收靶库创建唯一命名对象")
    args = parser.parse_args()
    call = session(args.base, "admin", "demo123")
    status, body = call("/api/v1/datasources")
    if status != 200:
        raise RuntimeError(f"无法获取数据源 HTTP {status}")
    data = body.get("items", body) if isinstance(body, dict) else body
    by_code = {d["code"]: d for d in data}
    for dialect, code in TARGETS.items():
        actual = by_code.get(code) or {}
        config, wanted = actual.get("conn") or {}, specs()[code]["conn"]
        if actual.get("type") != dialect or any(config.get(k) != wanted.get(k)
                                                  for k in ("host", "port", "database")):
            raise RuntimeError(f"{code} 与预期本地验收靶库不一致，拒绝执行")
    run_id = uuid.uuid4().hex[:8]
    cases = []
    for dialect, code in TARGETS.items():
        ds = by_code[code]
        for kind, sample, expected, decimal_name in samples():
            table = f"zz_sample_{kind}_{run_id}"
            status, draft = call(f"/api/v1/datasources/{ds['id']}/ddl/draft", {"sample": sample, "table": table})
            ir = draft.get("ir") or {} if isinstance(draft, dict) else {}
            cols = {c["name"]: c for c in ir.get("columns", [])}
            ddl = draft.get("ddl") or [] if isinstance(draft, dict) else []
            errors = []
            if status != 200 or draft.get("target") != dialect or ir.get("table") != table:
                errors.append(f"生成请求或目标错误 HTTP {status}")
            if {name: col.get("type") for name, col in cols.items()} != expected:
                errors.append("逻辑列名或类型与样本不符")
            if cols.get(decimal_name, {}).get("scale", -1) < 8:
                errors.append("小数位数不足，可能截断样本")
            text_name = "batch_no" if kind == "csv" else "serial_no"
            if cols.get(text_name, {}).get("length", 0) < max(len(str(row[1])) for row in sample["rows"]):
                errors.append("文本长度不足")
            if not ddl:
                errors.append("没有生成 DDL")
            errors.extend(dialect_checks(dialect, ddl, list(cols.values())))
            execution = {"status": "not_requested" if not args.execute else "not_run"}
            if args.execute and not errors:
                apply_status, applied = call(f"/api/v1/datasources/{ds['id']}/ddl/apply",
                                             {"ir": ir, "dry_run": False, "confirm": True})
                readback = applied.get("readback") or {}
                ok = (apply_status == 200 and readback.get("ok") is True
                      and applied.get("executed") == len(ddl) and applied.get("statements") == ddl)
                execution = {"status": "passed" if ok else "failed", "http_status": apply_status,
                             "executed": applied.get("executed"), "readback": readback,
                             "error": applied.get("error")}
            result = {"target": dialect, "source": code, "sample_format": kind, "sample": sample,
                      "table": table, "generation_ok": not errors, "generation_errors": errors,
                      "ir": ir, "ddl": ddl, "execution": execution}
            cases.append(result)
            print(f"{dialect}/{kind}: 生成 {'通过' if not errors else '失败'}；执行 {execution['status']}", flush=True)
    evidence = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "base": args.base,
                "scope": "10 个样本请求；Neo4j 仅回读约束/索引，无法从图 schema 强制属性类型",
                "cases": cases, "generation_passed": sum(c["generation_ok"] for c in cases),
                "execution_passed": sum(c["execution"]["status"] == "passed" for c in cases),
                "total": len(cases), "execution_requested": args.execute}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"证据：{out}")
    return 0 if evidence["generation_passed"] == 10 and (not args.execute or evidence["execution_passed"] == 10) else 1


if __name__ == "__main__":
    raise SystemExit(main())
