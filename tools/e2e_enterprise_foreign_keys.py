"""在本机金仓、达梦验收靶库创建唯一命名样本，对照声明外键和注释。"""
import argparse
import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import urllib.error
import urllib.request
from urllib.parse import urlparse
import uuid

import psycopg2
from psycopg2 import sql
from local.seed_sources import client, specs

ROOT = Path(__file__).resolve().parent.parent


def create_kingbase(run_id):
    parent, child = f"zz_fkp_{run_id}", f"zz_fkc_{run_id}"
    conf = specs()["srm"]
    cfg = conf["conn"]
    conn = psycopg2.connect(host=cfg["host"], port=cfg["port"], dbname=cfg["database"],
                            user=cfg["user"], password=conf["password"], connect_timeout=5)
    try:
        with conn, conn.cursor() as cur:
            p, c = sql.Identifier("PUBLIC", parent), sql.Identifier("PUBLIC", child)
            cur.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY)").format(p))
            cur.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, parent_id integer REFERENCES {} (id))").format(c, p))
            cur.execute(sql.SQL("COMMENT ON TABLE {} IS '外键验收子表'").format(c))
            cur.execute(sql.SQL("COMMENT ON COLUMN {}.parent_id IS '指向父记录'").format(c))
            cp = sql.Identifier("PUBLIC", f"zz_fkp2_{run_id}")
            cc = sql.Identifier("PUBLIC", f"zz_fkc2_{run_id}")
            cur.execute(sql.SQL("CREATE TABLE {} (tenant_id integer, key_id integer, "
                                "PRIMARY KEY (tenant_id,key_id))").format(cp))
            cur.execute(sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, parent_tenant integer, parent_key integer, "
                                "FOREIGN KEY (parent_tenant,parent_key) REFERENCES {} (tenant_id,key_id))").format(cc, cp))
    finally:
        conn.close()


def java(name, argument, env=None):
    jar = ROOT / "apps/core/lib/jdbc/DmJdbcDriver17.jar"
    result = subprocess.run(["java", "--class-path", str(jar), str(ROOT / f"tools/{name}.java"), argument],
                            check=True, capture_output=True, text=True, timeout=90, env=env)
    return result.stdout


def dm_baseline(table, readonly):
    env = dict(os.environ)
    if readonly:
        env["ZZ_DM_BASELINE_USER"] = "askdata_ro"
        env["ZZ_DM_BASELINE_PASSWORD"] = os.environ.get("ZZ_DM_RO_PASSWORD", "askdata_ro")
    else:
        env["ZZ_DM_BASELINE_USER"] = "SYSDBA"
        env["ZZ_DM_BASELINE_PASSWORD"] = os.environ.get("ZZ_PASSWORD", "zztest1234")
    lines = java("DamengForeignKeyBaseline", table, env=env).splitlines()
    decode = lambda v: None if v == "N" else base64.b64decode(v[1:]).decode()
    out = {"comment": None, "columns": {}, "foreign_keys": {}, "jdbc_imported_keys": {}}
    for line in lines:
        kind, *parts = line.split("\t")
        vals = [decode(x) for x in parts]
        if kind == "T":
            out["comment"] = vals[0]
        elif kind == "C":
            out["columns"][vals[0]] = vals[1]
        elif kind == "F":
            out["foreign_keys"][vals[0]] = ".".join(vals[1:])
        elif kind == "J":
            out["jdbc_imported_keys"][vals[0]] = ".".join(vals[1:])
    return out


def platform_values(detail):
    cols = detail["columns"]
    return {"comment": detail.get("comment"), "columns": {c["column_name"]: c.get("comment") for c in cols},
            "foreign_keys": {c["column_name"]: c["fk_ref"] for c in cols if c.get("fk_ref")
                             and (c.get("profile") or {}).get("fk_source") == "declared"}}


def gateway_denial_checks(base):
    """测试内部通道拒绝未鉴权、非法句柄和非法输入，不保存令牌。"""
    if urlparse(base).hostname not in ("127.0.0.1", "localhost", "::1"):
        raise RuntimeError("内部通道拒绝测试只允许本机地址")
    url = base.rstrip("/") + "/api/internal/v1/dm/foreign-keys"
    cases = [("unauthorized", False, "SYSDBA", 401),
             ("invalid_session", True, "SYSDBA", 410),
             ("invalid_input", True, "", 422)]
    results = []
    for name, authenticated, schema, expected in cases:
        headers = {"Content-Type": "application/json"}
        if authenticated:
            headers["Authorization"] = "Bearer " + os.environ.get("AI_PLANE_TOKEN", "dev-ai-plane-token")
        req = urllib.request.Request(url, data=json.dumps({"handle": "missing", "schema": schema, "table": "t"}).encode(),
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                status = response.status
        except urllib.error.HTTPError as error:
            status = error.code
        results.append({"name": name, "expected_status": expected, "status": status, "ok": status == expected})
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:3000")
    parser.add_argument("--out", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--execute", action="store_true", help="在本地验收靶库创建带随机后缀的测试表")
    mode.add_argument("--reuse", help="复用本脚本已创建的八位十六进制验收编号")
    args = parser.parse_args()
    call = client(args.base, "admin", "demo123")
    status, body = call("GET", "/datasources")
    if status != 200:
        raise RuntimeError("数据源列表不可用")
    sources = {s["code"]: s for s in body["items"]}
    for code in ("srm", "lims_ddl"):
        source, configured = sources[code], specs()[code]
        if source["type"] != configured["type"] or any((source.get("conn") or {}).get(k) != configured["conn"].get(k)
                                                        for k in ("host", "port", "database", "user")):
            raise RuntimeError(f"{code} 不是预期的本机验收靶库")
    run_id = args.reuse or uuid.uuid4().hex[:8]
    if not re.fullmatch(r"[a-f0-9]{8}", run_id):
        parser.error("--reuse 需要八位小写十六进制验收编号")
    child, parent = f"zz_fkc_{run_id}", f"zz_fkp_{run_id}"
    readonly_code = "lims_ro_" + run_id
    readonly_spec = specs()["lims"]
    if args.execute:
        status, created = call("POST", "/datasources", {"code": readonly_code, **readonly_spec})
        if status != 201:
            raise RuntimeError("专用只读数据源创建失败")
        sources[readonly_code] = created
        create_kingbase(run_id)
        java("DamengForeignKeyFixture", run_id)
    readonly_source = sources.get(readonly_code) or {}
    readonly_conn = readonly_source.get("conn") or {}
    if readonly_source.get("type") != "dameng" or any(
            readonly_conn.get(k) != readonly_spec["conn"].get(k) for k in ("host", "port", "database", "user")):
        raise RuntimeError("专用只读数据源配置与预期不一致")
    status, readonly_test = call("POST", f"/datasources/{readonly_source['id']}/test")
    if status != 200 or readonly_test.get("ok") is not True or readonly_test.get("readonly") is not True:
        raise RuntimeError("专用数据源未通过只读权限验证")
    gateway_checks = gateway_denial_checks(args.base)
    checks = []
    for code, schema in (("srm", "PUBLIC"), ("lims_ddl", "SYSDBA"), (readonly_code, "SYSDBA")):
        source = sources[code]
        status, scan = call("POST", f"/datasources/{source['id']}/introspect?wait=true")
        status2, tables = call("GET", f"/datasources/{source['id']}/tables")
        table = next((t for t in tables.get("items", []) if t["table_name"] == child and t["schema_name"] == schema), None)
        if status != 200 or scan.get("status") != "succeeded" or status2 != 200 or not table:
            checks.append({"source": code, "ok": False, "error": "扫描或定位样本表失败"})
            continue
        status, detail = call("GET", f"/tables/{table['id']}")
        actual = platform_values(detail) if status == 200 else {}
        expected = {"comment": "外键验收子表", "columns": {"id": None, "parent_id": "指向父记录"},
                    "foreign_keys": {"parent_id": f"{schema}.{parent}.id"}}
        item = {"source": code, "table": child, "ok": actual == expected, "expected": expected, "actual": actual}
        if code.startswith("lims"):
            item["jdbc_catalog"] = dm_baseline(child, readonly=code == readonly_code)
            item["connection_user"] = (source.get("conn") or {}).get("user")
            item["ok"] = item["ok"] and item["jdbc_catalog"]["jdbc_imported_keys"] == expected["foreign_keys"]
        checks.append(item)
        print(f"{'PASS' if item['ok'] else 'FAIL'} {code}/{child}", flush=True)
        if code == "srm":
            composite_name = f"zz_fkc2_{run_id}"
            composite = next((t for t in tables.get("items", []) if t["table_name"] == composite_name
                              and t["schema_name"] == schema), None)
            status, comp_detail = call("GET", f"/tables/{composite['id']}") if composite else (404, {})
            actual_fk = platform_values(comp_detail)["foreign_keys"] if status == 200 else {}
            expected_fk = {"parent_tenant": f"PUBLIC.zz_fkp2_{run_id}.tenant_id",
                           "parent_key": f"PUBLIC.zz_fkp2_{run_id}.key_id"}
            comp_ok = actual_fk == expected_fk
            checks.append({"source": code, "table": composite_name, "ok": comp_ok,
                           "expected_foreign_keys": expected_fk, "actual_foreign_keys": actual_fk})
            print(f"{'PASS' if comp_ok else 'FAIL'} {code}/{composite_name}", flush=True)
    evidence = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "fixture_parent": parent,
                "fixture_child": child, "scope": "实库创建声明外键与注释；达梦额外核对管理员和只读账号的目录可见性",
                "readonly_connection": {"code": readonly_code, "user": readonly_conn["user"],
                                        "verified": readonly_test.get("readonly"),
                                        "detail": readonly_test.get("readonly_detail")},
                "gateway_denial_checks": gateway_checks,
                "checks": checks, "passed": sum(c["ok"] for c in checks), "total": len(checks)}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{evidence['passed']}/{evidence['total']}；证据：{out}")
    return 0 if evidence["passed"] == evidence["total"] == 4 and all(c["ok"] for c in gateway_checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
