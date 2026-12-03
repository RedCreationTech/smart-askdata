"""通过 Neo4j 官方驱动独立核验业务节点标签、关系类型和属性。"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from neo4j import GraphDatabase
from local.seed_sources import client, specs

LABELS = {"Batch", "Deviation", "Equipment", "Material", "Product", "ProductionLine", "RootCause", "Supplier"}
RELATIONS = {"OCCURRED_ON", "ON_LINE", "PRODUCED_OF", "ROOT_CAUSE", "RUN_ON", "SUPPLIES", "USED_MATERIAL"}


def value_type(value):
    if isinstance(value, bool):
        return "Boolean"
    if isinstance(value, int):
        return "Integer"
    if isinstance(value, float):
        return "Float"
    if isinstance(value, list):
        return "List"
    if isinstance(value, dict):
        return "Map"
    return "String"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:3000")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    configured = specs()["trace"]
    call = client(args.base, "admin", "demo123")
    status, body = call("GET", "/datasources")
    items = body.get("items", body) if isinstance(body, dict) else body
    source = next((d for d in items if d["code"] == "trace"), None)
    if status != 200 or not source or source["type"] != "neo4j":
        raise RuntimeError("Neo4j 数据源不存在")
    if any((source.get("conn") or {}).get(k) != configured["conn"][k] for k in ("host", "port")):
        raise RuntimeError("平台连接地址与独立基准不一致")
    status, _ = call("POST", f"/datasources/{source['id']}/introspect?wait=true")
    if status != 200:
        raise RuntimeError(f"元数据扫描失败 HTTP {status}")
    status, body = call("GET", f"/datasources/{source['id']}/tables")
    if status != 200:
        raise RuntimeError(f"读取平台清单失败 HTTP {status}")
    tables = {t["table_name"]: t for t in body["items"] if t["schema_name"] == "graph"}
    checks = []
    cfg = configured["conn"]
    with GraphDatabase.driver(f"bolt://{cfg['host']}:{cfg['port']}", auth=(cfg["user"], configured["password"])) as driver:
        with driver.session() as session:
            labels = {r["label"] for r in session.run("CALL db.labels() YIELD label RETURN label")}
            relationships = {r["relationshipType"] for r in session.run(
                "CALL db.relationshipTypes() YIELD relationshipType RETURN relationshipType")}
            for kind, names in (("node", LABELS), ("relationship", RELATIONS)):
                for name in sorted(names):
                    projected = name if kind == "node" else "edge_" + name
                    query = (f"MATCH (n:`{name}`) RETURN properties(n) AS p" if kind == "node"
                             else f"MATCH ()-[n:`{name}`]->() RETURN properties(n) AS p")
                    types = {}
                    count = 0
                    for row in session.run(query):
                        count += 1
                        for key, value in row["p"].items():
                            if value is not None:
                                types.setdefault(key, set()).add(value_type(value))
                    builtins = {"node_id", "labels"} if kind == "node" else {
                        "rel_id", "start_id", "end_id", "start_label", "end_label"}
                    types = {k: v for k, v in types.items() if k not in builtins}
                    table = tables.get(projected)
                    status, detail = call("GET", f"/tables/{table['id']}") if table else (404, {})
                    columns = {c["column_name"]: c for c in detail.get("columns", [])} if status == 200 else {}
                    actual = {k: c["data_type"] for k, c in columns.items() if k not in builtins}
                    registered = name in (labels if kind == "node" else relationships)
                    identifier = "node_id" if kind == "node" else "rel_id"
                    ok = bool(count) and registered and set(actual) == set(types) and all(
                        actual[k] in values for k, values in types.items()) and bool(columns.get(identifier, {}).get("is_pk"))
                    checks.append({"kind": kind, "name": name, "count": count, "ok": ok,
                                   "expected_types": {k: sorted(v) for k, v in types.items()}, "actual_types": actual,
                                   "synthetic_id_is_pk": bool(columns.get(identifier, {}).get("is_pk"))})
                    print(f"{'PASS' if ok else 'FAIL'} {kind}/{name}", flush=True)
    evidence = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source": "trace",
                "scope": "业务标签和关系实例属性；主键是投影生成的 elementId，不是图数据库业务唯一约束",
                "checks": checks, "passed": sum(c["ok"] for c in checks), "total": len(checks)}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{evidence['passed']}/{evidence['total']}；证据：{out}")
    return 0 if evidence["passed"] == evidence["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
