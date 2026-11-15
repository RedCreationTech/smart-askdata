"""图关系挖掘闭环验收：口径披露、两跳邻居、最短路径对基准、全部简单路径、关系模式发现、挖掘结果回写治理对象。

前置：Core(:3110) 与 AI Plane(:8110) 已启动，Neo4j 数据源 kg 已授权。
运行：必须用带 neo4j 驱动的 Python（5-A2/5-A3 要直接问 Neo4j 拿官方基准结果，不经过平台）
    services/ai/.venv/bin/python tools/e2e_graphmine_flow.py --base http://127.0.0.1:3110
输出：docs/acceptance/evidence/closure/graphmine-mining.json
"""
import argparse
import json
import os
import re
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar


def client(base, username):
    jar = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def call(method, path, body=None):
        req = urllib.request.Request(
            base + "/api/v1" + path,
            method=method,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers={"Content-Type": "application/json"},
        )
        try:
            with opener.open(req) as response:
                raw = response.read().decode("utf-8")
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            raw = error.read().decode("utf-8")
            return error.code, json.loads(raw) if raw else None

    status, result = call("POST", "/auth/login", {"username": username, "password": "demo123"})
    assert status == 200, result
    return call


def check(ok, name, detail, steps):
    steps.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'} {name}: {json.dumps(detail, ensure_ascii=False)[:400]}")
    assert ok, (name, detail)


def neo4j_rows(uri, password, cypher, params=None):
    """独立基准: 直接用驱动问 Neo4j, 不经过平台 (5-A1 两跳可达集 / 5-A2 官方 shortestPath / 5-A3 社区内部边)。"""
    from neo4j import GraphDatabase
    driver = GraphDatabase.driver(uri, auth=("neo4j", password))
    try:
        with driver.session() as session:
            return [dict(record) for record in session.run(cypher, params or {})]
    finally:
        driver.close()


def card_of(max_out, max_in):
    if max_out <= 0 or max_in <= 0:
        return "many_to_many"
    if max_out <= 1 < max_in:
        return "many_to_one"
    if max_in <= 1 < max_out:
        return "one_to_many"
    if max_out <= 1 and max_in <= 1:
        return "one_to_one"
    return "many_to_many"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:3110")
    parser.add_argument("--datasource", default="kg")
    parser.add_argument("--neo4j-uri", default="bolt://127.0.0.1:57687")
    parser.add_argument("--neo4j-password", default=os.environ.get("NEO4J_LOCAL_PASSWORD", "askdata-local"))
    parser.add_argument(
        "--out",
        default="docs/acceptance/evidence/closure/graphmine-mining.json",
    )
    args = parser.parse_args()
    admin = client(args.base, "admin")
    analyst = client(args.base, "zhangwei")
    ds = args.datasource
    steps = []

    status, result = admin("GET", "/graphmine/datasources")
    codes = [d["code"] for d in result.get("items", [])] if result else []
    check(status == 200 and ds in codes, "datasource.authorized", {"status": status, "codes": codes}, steps)

    status, overview = admin("POST", "/graphmine/overview", {"datasource": ds})
    total_nodes = overview["overview"]["nodes"]
    total_rels = overview["overview"]["relationships"]
    check(status == 200 and total_nodes > 0 and total_rels > 0, "overview.graph_totals",
          {"nodes": total_nodes, "relationships": total_rels,
           "labels": [l["label"] for l in overview["overview"]["labels"]]}, steps)

    status, found = admin("POST", "/graphmine/search",
                          {"datasource": ds, "label": "Equipment", "keyword": "", "limit": 5})
    items = found.get("items", [])
    check(status == 200 and items, "search.equipment_nodes",
          {"count": len(items), "first": items[0]["name"] if items else None}, steps)

    status, nb = admin("POST", "/graphmine/neighbors",
                       {"datasource": ds, "node_id": items[0]["id"], "depth": 1, "limit": 600})
    check(status == 200 and nb.get("graph_nodes") == total_nodes
          and nb.get("scanned_nodes") == len(nb.get("nodes", []))
          and nb.get("scanned_edges") == len(nb.get("edges", []))
          and "sampled" in nb and "truncated" in nb,
          "neighbors.scope_disclosed",
          {"graph_nodes": nb.get("graph_nodes"), "graph_relationships": nb.get("graph_relationships"),
           "scanned_nodes": nb.get("scanned_nodes"), "scanned_edges": nb.get("scanned_edges"),
           "sampled": nb.get("sampled"), "truncated": nb.get("truncated"), "depth": nb.get("depth")}, steps)

    neighbor_ids = [n["id"] for n in nb.get("nodes", []) if n["id"] != nb["root"]["id"]]
    check(bool(neighbor_ids), "neighbors.has_adjacent_node",
          {"count": len(neighbor_ids)}, steps)
    from_id, to_id = nb["root"]["id"], neighbor_ids[0]

    # 5-A1 关系查询 >=2 跳: 平台 depth=2 的节点集要与驱动独立算出的 2 跳可达集完全相同
    status, nb2 = admin("POST", "/graphmine/neighbors",
                        {"datasource": ds, "node_id": from_id, "depth": 2, "limit": 600})
    ids2 = [n["id"] for n in nb2.get("nodes", [])]
    exact2 = [r for r in neo4j_rows(
        args.neo4j_uri, args.neo4j_password,
        "MATCH (a) WHERE elementId(a) = $root "
        "MATCH p = shortestPath((a)-[*1..2]-(b)) WHERE b <> a "
        "RETURN DISTINCT elementId(b) AS id", {"root": from_id})]
    baseline2 = {r["id"] for r in exact2}
    hop_rows = neo4j_rows(
        args.neo4j_uri, args.neo4j_password,
        "MATCH (a) WHERE elementId(a) = $root "
        "UNWIND $ids AS i MATCH (b) WHERE elementId(b) = i "
        "MATCH p = shortestPath((a)-[*]-(b)) RETURN length(p) AS hops",
        {"root": from_id, "ids": [x for x in ids2 if x != from_id]})
    max_hops = max((r["hops"] for r in hop_rows), default=0)
    check(status == 200 and nb2.get("depth") == 2 and set(ids2) == baseline2 | {from_id}
          and max_hops == 2 and len(ids2) == len(baseline2) + 1 and not nb2.get("truncated"),
          "neighbors.two_hop_set_matches_neo4j",
          {"depth": nb2.get("depth"), "platform_nodes": len(ids2),
           "neo4j_two_hop_nodes": len(baseline2), "max_hops_in_returned_set": max_hops,
           "sampled": nb2.get("sampled"), "truncated": nb2.get("truncated"),
           "missing_in_platform": sorted(baseline2 - set(ids2))[:5],
           "extra_in_platform": sorted((set(ids2) - {from_id}) - baseline2)[:5]}, steps)

    status, ap = admin("POST", "/graphmine/all-paths",
                       {"datasource": ds, "from_id": from_id, "to_id": to_id,
                        "max_depth": 3, "max_paths": 5})
    paths = ap.get("paths", [])
    pairs = {frozenset((a["id"], b["id"]))
             for p in paths for a, b in zip(p["nodes"], p["nodes"][1:])}
    edge_pairs = {frozenset((e["source"], e["target"])) for e in ap.get("edges", [])}
    union_ids = {n["id"] for p in paths for n in p["nodes"]}
    check(status == 200 and ap.get("found") and 1 <= ap["path_count"] <= 5
          and ap.get("hop_spread") and union_ids == {n["id"] for n in ap.get("nodes", [])}
          and edge_pairs == pairs,
          "all_paths.enumerated_and_renderable",
          {"path_count": ap.get("path_count"), "hop_spread": ap.get("hop_spread"),
           "max_depth": ap.get("max_depth"), "max_paths": ap.get("max_paths"),
           "nodes": len(ap.get("nodes", [])), "edges": len(ap.get("edges", [])),
           "reachable_nodes": ap.get("reachable_nodes"), "graph_nodes": ap.get("graph_nodes"),
           "truncated": ap.get("truncated")}, steps)

    check(status == 200 and ap.get("graph_relationships") == total_rels
          and ap.get("scanned_nodes") == ap.get("reachable_nodes")
          and isinstance(ap.get("scanned_edges"), int) and ap["scanned_edges"] >= len(ap.get("edges", []))
          and ap.get("graph_nodes") == total_nodes,
          "all_paths.scope_disclosed",
          {"graph_nodes": ap.get("graph_nodes"), "graph_relationships": ap.get("graph_relationships"),
           "scanned_nodes": ap.get("scanned_nodes"), "scanned_edges": ap.get("scanned_edges"),
           "render_edges": len(ap.get("edges", [])), "sampled": ap.get("sampled")}, steps)

    status, capped = admin("POST", "/graphmine/all-paths",
                           {"datasource": ds, "from_id": from_id, "to_id": to_id,
                            "max_depth": 3, "max_paths": 1})
    check(status == 200 and capped.get("path_count") == 1 and capped.get("truncated") is True,
          "all_paths.cap_disclosed",
          {"path_count": capped.get("path_count"), "truncated": capped.get("truncated")}, steps)

    status, bad = admin("POST", "/graphmine/all-paths",
                        {"datasource": ds, "from_id": from_id, "to_id": from_id, "max_depth": 3})
    check(status == 422 and bad.get("error", {}).get("code") == "graph.path_same_node",
          "all_paths.same_endpoint_rejected", {"status": status, "error": bad}, steps)

    # 5-A2 最短路径: 先由驱动取 Neo4j 官方 shortestPath 作基准, 再与平台结果逐跳核对
    pair = neo4j_rows(
        args.neo4j_uri, args.neo4j_password,
        "MATCH (a) WHERE elementId(a) = $root "
        "MATCH p = shortestPath((a)-[*1..4]-(b)) WHERE b <> a "
        "RETURN elementId(b) AS to_id, length(p) AS hops, "
        "[n IN nodes(p) | elementId(n)] AS ids ORDER BY hops DESC LIMIT 1",
        {"root": from_id})[0]
    far_id, official_hops, official_ids = pair["to_id"], pair["hops"], pair["ids"]
    check(official_hops >= 2, "shortest_path.baseline_pair_is_multi_hop",
          {"hops": official_hops, "from": from_id, "to": far_id}, steps)

    status, sp = admin("POST", "/graphmine/shortest-path",
                       {"datasource": ds, "from_id": from_id, "to_id": far_id, "max_depth": 10})
    sp_ids = [n["id"] for n in sp.get("nodes", [])]
    hops_pairs = [[x, y] for x, y in zip(sp_ids, sp_ids[1:])]
    connect = neo4j_rows(
        args.neo4j_uri, args.neo4j_password,
        "UNWIND $pairs AS pr "
        "MATCH (a) WHERE elementId(a) = pr[0] MATCH (b) WHERE elementId(b) = pr[1] "
        "OPTIONAL MATCH (a)-[r]-(b) RETURN pr[0] AS x, pr[1] AS y, count(r) AS rels",
        {"pairs": hops_pairs})
    unconnected = ["%s→%s" % (c["x"], c["y"]) for c in connect if c["rels"] < 1]
    check(status == 200 and sp.get("found") is True and sp.get("length") == official_hops
          and len(sp.get("nodes", [])) == official_hops + 1
          and len(sp.get("edges", [])) == official_hops
          and sp_ids[0] == from_id and sp_ids[-1] == far_id
          and len(set(sp_ids)) == len(sp_ids)
          and len(connect) == len(hops_pairs) and not unconnected
          and sp.get("graph_nodes") == total_nodes,
          "shortest_path.matches_neo4j_official",
          {"platform_hops": sp.get("length"), "neo4j_shortestPath_hops": official_hops,
           "max_depth": sp.get("max_depth"), "nodes": len(sp.get("nodes", [])),
           "edges": len(sp.get("edges", [])),
           "same_sequence_as_official": sp_ids == official_ids,
           "platform_ids": sp_ids, "neo4j_ids": official_ids,
           "unconnected_hops": unconnected}, steps)

    status, too_shallow = admin("POST", "/graphmine/shortest-path",
                                {"datasource": ds, "from_id": from_id, "to_id": far_id,
                                 "max_depth": official_hops - 1})
    status2, exact = admin("POST", "/graphmine/shortest-path",
                           {"datasource": ds, "from_id": from_id, "to_id": far_id,
                            "max_depth": official_hops})
    check(status == 200 and too_shallow.get("found") is False
          and too_shallow.get("nodes") == [] and "最大深度" in (too_shallow.get("message") or "")
          and status2 == 200 and exact.get("found") is True
          and exact.get("length") == official_hops and exact.get("max_depth") == official_hops,
          "shortest_path.max_depth_is_enforced",
          {"official_hops": official_hops, "found_at_depth_minus_one": too_shallow.get("found"),
           "message_at_depth_minus_one": too_shallow.get("message"),
           "length_at_exact_depth": exact.get("length"),
           "max_depth_echo": exact.get("max_depth")}, steps)

    status, disc = admin("POST", "/graphmine/patterns", {"datasource": ds, "limit": 200})
    patterns = disc.get("patterns", [])
    mismatched = [p for p in patterns
                  if p["cardinality"] != card_of(p.get("max_out", 0), p.get("max_in", 0))]
    no_evidence = [p for p in patterns if "度数" not in (p.get("cardinality_reason") or "")]
    check(status == 200 and disc.get("pattern_count") == len(patterns) > 0
          and disc.get("graph_nodes") == total_nodes
          and disc.get("graph_relationships") == total_rels
          and not mismatched and not no_evidence
          and all(p["count"] > 0 for p in patterns),
          "patterns.cardinality_from_real_degrees",
          {"pattern_count": disc.get("pattern_count"), "graph_nodes": disc.get("graph_nodes"),
           "graph_relationships": disc.get("graph_relationships"), "truncated": disc.get("truncated"),
           "mismatched": mismatched[:3], "missing_evidence": len(no_evidence),
           "sample": [{"from_label": patterns[0]["from_label"], "rel_type": patterns[0]["rel_type"],
                       "to_label": patterns[0]["to_label"], "count": patterns[0]["count"],
                       "max_out": patterns[0]["max_out"], "max_in": patterns[0]["max_in"],
                       "cardinality": patterns[0]["cardinality"],
                       "reason": patterns[0]["cardinality_reason"]}]}, steps)

    # 5-A3 社区发现: 先用默认规模验证"抽样口径如实披露", 再用全图跑 Louvain
    status, com600 = admin("POST", "/graphmine/communities", {"datasource": ds})
    check(status == 200 and com600.get("graph_nodes") == total_nodes
          and com600.get("scope_limit") == 600 and com600.get("scanned_nodes") < total_nodes
          and com600.get("sampled") is True
          and len(com600.get("assignment", {})) == com600.get("scanned_nodes"),
          "community.sampled_scope_disclosed",
          {"scope_limit": com600.get("scope_limit"), "scanned_nodes": com600.get("scanned_nodes"),
           "graph_nodes": com600.get("graph_nodes"), "sampled": com600.get("sampled")}, steps)

    status, com = admin("POST", "/graphmine/communities", {"datasource": ds, "limit": 2000})
    communities = com.get("communities", [])
    assignment = com.get("assignment", {})
    sizes = sorted((c["size"] for c in communities), reverse=True)
    check(status == 200 and com.get("graph_nodes") == total_nodes >= 500
          and com.get("scanned_nodes") == total_nodes and com.get("sampled") is False
          and len(communities) >= 2
          and bool(com.get("algorithm")) and com.get("modularity") is not None
          and len(assignment) == com.get("scanned_nodes")
          and sum(c["size"] for c in communities) == com.get("scanned_nodes"),
          "community.louvain_on_full_real_graph",
          {"algorithm": com.get("algorithm"), "graph_nodes": com.get("graph_nodes"),
           "graph_relationships": com.get("graph_relationships"),
           "scanned_nodes": com.get("scanned_nodes"), "scanned_edges": com.get("scanned_edges"),
           "scope_limit": com.get("scope_limit"), "sampled": com.get("sampled"),
           "community_count": len(communities), "top_sizes": sizes[:5],
           "modularity": com.get("modularity"), "elapsed_ms": com.get("elapsed_ms")}, steps)

    # 抽样 3 个社区: 用驱动直接问 Neo4j 数"社区内部边"和成员标签, 独立核对平台划分不是凭空分组
    member_ids = {}
    for node_id, cid in assignment.items():
        member_ids.setdefault(cid, []).append(node_id)
    picked = sorted(communities, key=lambda c: -c["size"])[:3]
    samples = []
    for c in picked:
        ids = member_ids.get(c["id"], [])
        internal = neo4j_rows(args.neo4j_uri, args.neo4j_password,
                              "MATCH (a)-[r]->(b) WHERE elementId(a) IN $ids AND elementId(b) IN $ids "
                              "AND a <> b RETURN count(r) AS n", {"ids": ids})[0]["n"]
        reach = neo4j_rows(args.neo4j_uri, args.neo4j_password,
                          "MATCH (a) WHERE elementId(a) = $s "
                          "MATCH (b) WHERE elementId(b) = $t "
                          "MATCH p = shortestPath((a)-[*]-(b)) RETURN length(p) AS hops",
                          {"s": ids[0], "t": ids[len(ids) // 2]})[0]["hops"]
        gone = neo4j_rows(args.neo4j_uri, args.neo4j_password,
                          "UNWIND $ids AS i MATCH (n) WHERE elementId(n) = i RETURN count(n) AS found",
                          {"ids": ids})[0]["found"]
        samples.append({"community": c["id"], "name": c["name"], "size": c["size"],
                        "internal_edges_neo4j": internal, "sample_pair_hops": reach,
                        "members_found_in_neo4j": gone, "members_expected": len(ids)})
    check(all(s["internal_edges_neo4j"] > 0 and s["members_found_in_neo4j"] == s["members_expected"]
              and s["sample_pair_hops"] is not None for s in samples),
          "community.three_sampled_communities_verified_against_neo4j",
          {"samples": samples,
           "口径": "内部边与成员存在性由 Neo4j 驱动独立统计; 抽样两点的跳数用官方 shortestPath 计算"}, steps)

    def slug(x):
        return re.sub(r"_+$", "", re.sub(r"^_+", "", re.sub(r"[^a-z0-9]+", "_", x.lower())))

    def refs_for(p):
        return ["entity." + slug(p["from_label"]), "entity." + slug(p["to_label"]),
                "ontrel.%s__%s__%s" % (slug(p["from_label"]), slug(p["rel_type"]),
                                       slug(p["to_label"]))]

    status, objects_before = admin("GET", "/semantic/objects")
    refs_before = {o["ref"] for o in objects_before.get("items", [])} if objects_before else set()
    check(status == 200, "workspace.listed", {"count": len(refs_before)}, steps)

    # 与界面行为一致: 一次回写全部发现的模式; 优先未回写过的, 这样同一次运行既证明「能创建」也证明「重复运行不产生重复对象」
    fresh = [p for p in patterns if not (set(refs_for(p)) & refs_before)]
    chosen, seen_keys = [], set()
    for p in fresh + patterns:
        key = (p["from_label"], p["rel_type"], p["to_label"])
        if key not in seen_keys:
            seen_keys.add(key)
            chosen.append(p)
    expect_new = bool(fresh)
    selected = [{"from_label": p["from_label"], "rel_type": p["rel_type"], "to_label": p["to_label"]}
                for p in chosen]
    labels = sorted({l for p in chosen for l in (p["from_label"], p["to_label"])})
    expected_refs = (["entity." + slug(l) for l in labels]
                     + [r for p in chosen for r in refs_for(p) if r.startswith("ontrel.")])

    status, denied = analyst("POST", "/graphmine/writeback",
                             {"datasource": ds, "patterns": selected, "confirm": False})
    check(status == 403, "writeback.permission_required",
          {"status": status, "error": denied}, steps)

    status, preview = admin("POST", "/graphmine/writeback",
                            {"datasource": ds, "patterns": selected, "confirm": False})
    would = preview.get("would_create", [])
    reused = preview.get("reused", [])
    skipped = preview.get("skipped", [])
    would_refs = [i["ref"] for i in would]
    kinds = sorted({i["kind"] for i in would})
    covered = {r["ref"] for r in reused} | {i["ref"] for i in skipped} | set(would_refs)
    check(status == 200 and preview.get("dry_run") is True
          and preview.get("selected") == len(selected)
          and preview.get("discovered") == len(patterns)
          and preview.get("graph") == {"nodes": total_nodes, "relationships": total_rels}
          and len(would_refs) == len(set(would_refs))
          and not (set(would_refs) & refs_before)
          and set(expected_refs) <= covered
          and (not expect_new or {"dataset", "dimension", "entity",
                                  "entity_relationship"} <= set(kinds))
          and all(i.get("reason") for i in skipped),
          "writeback.dry_run_preview",
          {"dry_run": preview.get("dry_run"), "discovered": preview.get("discovered"),
           "selected": preview.get("selected"), "graph": preview.get("graph"),
           "expect_new": expect_new, "fresh_patterns": len(fresh),
           "would_create": len(would), "kinds": kinds, "reused": len(reused),
           "skipped": skipped[:3], "would_refs": would_refs[:8]}, steps)

    status, done = admin("POST", "/graphmine/writeback",
                         {"datasource": ds, "patterns": selected, "confirm": True})
    created = done.get("created", [])
    created_refs = [c["ref"] for c in created]
    check(status == 200 and done.get("dry_run") is False
          and sorted(created_refs) == sorted(would_refs)
          and (created_refs or not expect_new)
          and all(c.get("status") == "created" for c in created)
          and not done.get("reference_errors"),
          "writeback.created_drafts",
          {"created": len(created), "reused": len(done.get("reused", [])),
           "skipped": len(done.get("skipped", [])),
           "reference_errors": done.get("reference_errors"),
           "workspace_errors": done.get("workspace_errors"),
           "created_refs": created_refs[:12]}, steps)

    status, objects_after = admin("GET", "/semantic/objects")
    refs_after = {o["ref"] for o in objects_after.get("items", [])} if objects_after else set()
    missing = [r for r in expected_refs if r not in refs_after]
    check(status == 200 and not missing and (refs_after - refs_before) == set(created_refs),
          "writeback.visible_in_workspace",
          {"new_refs": sorted(refs_after - refs_before)[:12], "missing": missing}, steps)

    # 5-C1: 回写到本体的对象必须带来源, 否则无法回答"这条关系凭什么在这儿"
    status, onto = admin("GET", "/semantic/ontology")
    onto_objects = onto.get("objects", []) if onto else []
    onto_refs = {o["ref"] for o in onto_objects}
    missing = [r for r in expected_refs if r not in onto_refs]
    # 工作区允许同时保存多个图源的挖掘结果；本轮只核验当前数据源，不能把其他来源误判为本轮产物。
    mined = [o for o in onto_objects
             if (o.get("definition") or {}).get("provenance", {}).get("mode") == "graph_mining"
             and o["definition"]["provenance"].get("datasource") == ds
             and o.get("ref") in expected_refs]
    mined_refs = {o["ref"] for o in mined}
    unmined = [r for r in expected_refs if r.startswith("ontrel.") and r not in mined_refs]
    absent_sample = [o["ref"] for o in mined if o["kind"] == "entity_relationship"
                     and not (o["definition"]["provenance"].get("sample") or {}).get("from_id")]
    check(status == 200 and not missing and not unmined and not absent_sample,
          "writeback.visible_in_ontology_with_provenance",
          {"expected_refs": expected_refs, "missing": missing,
           "ontology_objects": len(onto_refs),
           "graph_mining_objects": len(mined),
           "graph_mining_kinds": {k: sum(1 for o in mined if o["kind"] == k)
                                  for k in sorted({o["kind"] for o in mined})},
           "without_origin": unmined, "without_sample": absent_sample}, steps)

    status, again = admin("POST", "/graphmine/writeback",
                          {"datasource": ds, "patterns": selected, "confirm": False})
    recheck = again.get("would_create", [])
    re_reused = again.get("reused", [])
    re_skipped = again.get("skipped", [])
    ontrel_skips = [i for i in re_skipped if i["kind"] == "entity_relationship"]
    covered_again = ({r["ref"] for r in re_reused} | {i["ref"] for i in re_skipped}
                     | {i["ref"] for i in recheck})
    check(status == 200 and not recheck and ontrel_skips
          and all(i.get("reason") == "object.exists" for i in ontrel_skips)
          and set(expected_refs) <= covered_again,
          "writeback.idempotent_no_duplicates",
          {"would_create": len(recheck), "reused": len(re_reused),
           "skipped": len(re_skipped), "uncovered": sorted(set(expected_refs) - covered_again),
           "ontrel_skips": ontrel_skips[:3]}, steps)

    status, cypher = admin("POST", "/graphmine/cypher",
                           {"datasource": ds, "cypher": "MATCH (n) RETURN n LIMIT 5", "limit": 5})
    check(status == 200 and cypher.get("row_count") == 5, "cypher.readonly_rows",
          {"row_count": cypher.get("row_count")}, steps)
    status, denied_write = admin("POST", "/graphmine/cypher",
                                 {"datasource": ds, "cypher": "MATCH (n) DETACH DELETE n", "limit": 5})
    check(status == 422 and denied_write.get("error", {}).get("code") == "graph.cypher_readonly",
          "cypher.write_rejected", {"status": status, "error": denied_write}, steps)

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    evidence = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "base": args.base, "datasource": ds,
                "graph": {"nodes": total_nodes, "relationships": total_rels},
                "steps": steps, "all_passed": all(s["ok"] for s in steps)}
    # 真浏览器走查的证据由人工产生并写进同一份 JSON, 重跑本脚本时保留下来
    if os.path.exists(args.out):
        with open(args.out, encoding="utf-8") as f:
            prior = json.load(f)
        for key in ("browser_walkthrough",):
            if prior.get(key):
                evidence[key] = prior[key]
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(evidence, f, ensure_ascii=False, indent=2, default=str)
    print(f"\n证据已写入 {args.out} ({len(steps)} 项检查)")


if __name__ == "__main__":
    main()
