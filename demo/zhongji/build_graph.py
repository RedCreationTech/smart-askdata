#!/usr/bin/env python3
"""构建中机实验业务本体知识图谱 (zz-neo4j-test / zj_kg)。

仅使用 ZJ* 标签，清理时也只删除 ZJ* 节点，绝不触碰现有质量追溯图谱 (Batch/Equipment 等)。

    services/ai/.venv/bin/python demo/zhongji/build_graph.py
"""
from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import generate as g  # noqa: E402
import schema as zj  # noqa: E402
from neo4j import GraphDatabase  # noqa: E402

URI = os.environ.get("ZJ_NEO4J_URI", f"bolt://127.0.0.1:{os.environ.get('ZZ_NEO4J_PORT', '17687')}")
AUTH = ("neo4j", os.environ.get("ZZ_PASSWORD", "zztest1234"))

AWARD_CANDIDATES = {
    "质量之星": "ST0012",
    "效率之星": "ST0025",
    "创收之星": "ST0008",
    "技术突破之星": "ST0041",
    "设备守护之星": "ST0066",
}


def main():
    t0 = time.monotonic()
    ctx = g.build_context()
    tmap = {t["table"]: t for t in zj.LIMS_TABLES + zj.EAM_TABLES}
    oos = g.generate_table("oos_record", tmap["oos_record"], ctx)
    staff_lab = {e[0]: e[2] for e in ctx["employees"]}

    driver = GraphDatabase.driver(URI, auth=AUTH)
    with driver.session() as s:
        s.run("MATCH (n) WHERE any(l IN labels(n) WHERE l STARTS WITH 'ZJ') DETACH DELETE n").consume()
        for label, prop in [("ZJLab", "lab_code"), ("ZJStaff", "staff_no"), ("ZJCatalog", "catalog_code"),
                            ("ZJMethod", "method_code"), ("ZJEquipment", "equip_code"), ("ZJProject", "project_no")]:
            s.run(f"CREATE CONSTRAINT zj_{label.lower()} IF NOT EXISTS FOR (n:{label}) REQUIRE n.{prop} IS UNIQUE").consume()

        def batch(cypher, rows):
            for i in range(0, len(rows), 2000):
                s.run(cypher, rows=rows[i:i + 2000]).consume()

        batch("UNWIND $rows AS r MERGE (l:ZJLab {lab_code: r.lab_code}) SET l.lab_name = r.lab_name, l.manager_no = r.manager_no",
              [{"lab_code": c, "lab_name": n, "manager_no": m} for c, n, m, _ in ctx["departments"][:8]])
        batch("UNWIND $rows AS r MERGE (e:ZJStaff {staff_no: r.staff_no}) "
              "SET e.staff_name = r.staff_name, e.lab_code = r.lab_code, e.job_title = r.job_title, e.skill_level = r.skill_level "
              "WITH e, r MATCH (l:ZJLab {lab_code: r.lab_code}) MERGE (e)-[:BELONGS_TO]->(l)",
              [{"staff_no": e[0], "staff_name": e[1], "lab_code": e[2], "job_title": e[3], "skill_level": e[5]}
               for e in ctx["employees"]])
        batch("UNWIND $rows AS r MERGE (m:ZJMethod {method_code: r.method_code}) "
              "SET m.method_name = r.method_name, m.current_version = r.current_version",
              [{"method_code": m[0], "method_name": m[1], "current_version": m[3]} for m in ctx["methods"]])
        batch("UNWIND $rows AS r MERGE (c:ZJCatalog {catalog_code: r.catalog_code}) "
              "SET c.catalog_id = r.catalog_id, c.catalog_name = r.catalog_name, c.category = r.category, "
              "c.lab_code = r.lab_code, c.difficulty = r.difficulty, c.is_star = r.is_star, c.standard_price = r.standard_price "
              "WITH c, r MATCH (l:ZJLab {lab_code: r.lab_code}) MERGE (c)-[:EXECUTED_IN]->(l) "
              "WITH c, r MATCH (m:ZJMethod {method_code: r.method_code}) MERGE (c)-[:USES_METHOD]->(m)",
              [{"catalog_code": c[1], "catalog_id": c[0], "catalog_name": c[2], "category": c[3],
                "lab_code": ctx["cat_lab"][c[1]], "difficulty": c[7], "is_star": c[1] in zj.STAR_CATALOG_CODES,
                "standard_price": float(c[4]), "method_code": c[8]} for c in ctx["catalogs"]])
        batch("UNWIND $rows AS r MERGE (e:ZJEquipment {equip_code: r.equip_code}) "
              "SET e.equip_name = r.equip_name, e.lab_code = r.lab_code, e.lab_name = r.lab_name, "
              "e.equip_status = r.equip_status, e.is_bottleneck = r.is_bottleneck, e.is_old = r.is_old "
              "WITH e, r MATCH (l:ZJLab {lab_code: r.lab_code}) MERGE (e)-[:LOCATED_IN]->(l)",
              [{"equip_code": e[1], "equip_name": e[2], "lab_code": e[4], "lab_name": e[5], "equip_status": e[11],
                "is_bottleneck": e[1] in zj.BOTTLENECK_EQUIP, "is_old": e[1] in zj.OLD_EQUIP} for e in ctx["equips"]])
        cat_cat = {c[1]: c[3] for c in ctx["catalogs"]}
        batch("""
            UNWIND $rows AS r
            MATCH (c:ZJCatalog {catalog_code: r.catalog_code}), (e:ZJEquipment {equip_code: r.equip_code})
            MERGE (e)-[:SUPPORTS]->(c)
        """, [{"catalog_code": code, "equip_code": eq[1]}
              for code, lab in ctx["cat_lab"].items()
              for cid in ctx["catalog_equip_cat"].get(cat_cat[code], [])
              for eq in ctx["equips_by_cat"][cid] if eq[4] == lab])
        batch("UNWIND $rows AS r MERGE (p:ZJProject {project_no: r.project_no}) "
              "SET p.project_name = r.project_name, p.year = r.year, p.project_state = r.state "
              "WITH p, r MATCH (c:ZJCatalog {catalog_id: r.catalog_id}), (st:ZJStaff {staff_no: r.lead_staff_no}) "
              "MERGE (p)-[:OF_CATALOG]->(c) MERGE (p)-[:LED_BY]->(st)",
              [{"project_no": p[1], "project_name": p[2], "catalog_id": p[3], "lead_staff_no": p[4],
                "year": p[5].year, "state": p[6]} for p in ctx["projects"]])
        batch("UNWIND $rows AS r MERGE (a:ZJAwardRule {award_name: r.award_name}) "
              "SET a.weight = r.weight, a.rule_desc = r.rule_desc, a.year = 2026 "
              "WITH a, r MATCH (st:ZJStaff {staff_no: r.staff_no}) MERGE (a)-[:CANDIDATE]->(st)",
              [{"award_name": k, "staff_no": AWARD_CANDIDATES[k], "weight": w, "rule_desc": desc}
               for k, w, desc in [("质量之星", 0.30, "一次成功率≥99%且年度零主要OOS"),
                                  ("效率之星", 0.25, "有效工时、加班攻关与任务量前3"),
                                  ("创收之星", 0.25, "负责项目营业收入与毛利前3"),
                                  ("技术突破之星", 0.10, "高难度项目一次通过率与新方法开发"),
                                  ("设备守护之星", 0.10, "设备完好率、校准合格率与停机压降")]])
        batch("UNWIND $rows AS r MERGE (c:ZJOOSCause {cause: r.cause}) "
              "WITH c, r MATCH (st:ZJStaff {staff_no: r.assignee}) "
              "MERGE (o:ZJOOS {oos_no: r.oos_no}) SET o.level = r.level, o.year = r.year "
              "MERGE (o)-[:HAS_CAUSE]->(c) MERGE (o)-[:RESPONSIBLE]->(st)",
              [{"oos_no": o[1], "assignee": o[4], "level": o[5], "cause": o[6], "year": o[7].year}
               for o in oos if o[7].year == 2026])
        s.run("""
            UNWIND $rows AS r
            MATCH (e:ZJEquipment {equip_code: r.equip_code}), (st:ZJStaff {staff_no: r.staff_no})
            MERGE (st)-[:GUARDS]->(e)
        """, rows=[{"equip_code": "EQ0066", "staff_no": zj.AWARD_STAFF["guardian"]}]).consume()

        stats = s.run("MATCH (n) WHERE any(l IN labels(n) WHERE l STARTS WITH 'ZJ') "
                      "WITH count(n) AS nodes MATCH ()-[r]->() WHERE type(r) IN "
                      "['BELONGS_TO','EXECUTED_IN','USES_METHOD','LOCATED_IN','SUPPORTS','OF_CATALOG','LED_BY','CANDIDATE','HAS_CAUSE','RESPONSIBLE','GUARDS'] "
                      "RETURN nodes, count(r) AS rels").single()
        print(f"中机实验知识图谱构建完成: {stats['nodes']} 节点 / {stats['rels']} 关系, 耗时 {time.monotonic() - t0:.1f}s")
    driver.close()


if __name__ == "__main__":
    main()
