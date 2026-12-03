"""Neo4j 图挖掘引擎: 所有查询只读, 返回统一的 {nodes, edges} 供前端 G6 渲染。

调用方 (Core) 负责数据源授权; 这里只做图算法与结果整形。
社区发现优先使用 Neo4j GDS (企业版/装了插件的实例), 否则导出子图后用 NetworkX Louvain。
"""
from __future__ import annotations

import datetime as dt
import re
import time
from typing import Any, Optional

MAX_LIMIT = 2000
NAME_KEYS = ("name", "title", "名称", "装备名称", "批次号", "工序名称", "设备名称",
             "supplier_name", "defect_type", "code")

WRITE_KEYWORDS = re.compile(
    r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|ALTER|LOAD|FOREACH|GRANT|DENY|REVOKE)\b"
    r"|\bCALL\s+(?!db\.|gds\.)",
    re.I,
)


class GraphMineError(Exception):
    def __init__(self, code: str, message: str, **details: Any):
        self.code, self.message, self.details = code, message, details
        super().__init__(message)


def _cfg(conns, datasource: str) -> dict:
    cfg = conns.resolve(datasource)
    if cfg is None:
        raise GraphMineError("graph.datasource_not_found", f"数据源 {datasource} 未配置")
    if cfg.get("type") != "neo4j":
        raise GraphMineError("graph.not_neo4j", f"数据源 {datasource} 不是 Neo4j 图数据库")
    return cfg


def _driver(conns, datasource: str):
    try:
        from neo4j import GraphDatabase
    except ImportError:
        raise GraphMineError("graph.driver_missing", "Neo4j 驱动未安装: pip install neo4j") from None
    cfg = _cfg(conns, datasource)
    uri = cfg.get("uri") or f"bolt://{cfg.get('host', 'localhost')}:{int(cfg.get('port', 7687))}"
    try:
        driver = GraphDatabase.driver(
            uri,
            auth=(cfg.get("user", "neo4j"), cfg.get("password", "")),
            connection_timeout=10,
        )
        driver.verify_connectivity()
        return driver
    except Exception as e:  # noqa: BLE001
        raise GraphMineError("graph.connect_failed", f"连接 Neo4j 失败: {_err(e)}") from None


def _err(e: Exception) -> str:
    lines = [ln.strip() for ln in str(e).strip().splitlines() if ln.strip()]
    return (lines[0] if lines else type(e).__name__)[:300]


def _val(v: Any) -> Any:
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    if hasattr(v, "isoformat"):
        try:
            return v.isoformat()
        except Exception:  # noqa: BLE001
            pass
    if isinstance(v, (list, tuple)):
        return [_val(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _val(x) for k, x in v.items()}
    return str(v)


def _name(node) -> str:
    props = dict(node)
    for k in NAME_KEYS:
        v = props.get(k)
        if isinstance(v, str) and v.strip():
            label = v.strip()
            if k == "name" and isinstance(props.get("event_no"), str):
                return f"{label} · {props['event_no']}"
            return label
    for v in props.values():
        if isinstance(v, str) and 0 < len(v) <= 40:
            return v
    labels = sorted(node.labels)
    return f"{labels[0] if labels else 'Node'} {str(node.element_id)[-6:]}"


def _node_json(n) -> dict:
    labels = sorted(n.labels)
    return {
        "id": n.element_id,
        "labels": labels,
        "label": labels[0] if labels else "Node",
        "name": _name(n),
        "props": {str(k): _val(v) for k, v in dict(n).items()},
    }


def _rel_json(r) -> dict:
    return {
        "id": r.element_id,
        "source": r.start_node.element_id,
        "target": r.end_node.element_id,
        "type": r.type,
        "props": {str(k): _val(v) for k, v in dict(r).items()},
    }


def _clamp(v: Any, lo: int, hi: int, default: int) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _collect_paths(paths) -> dict:
    nodes: dict[str, dict] = {}
    edges: dict[str, dict] = {}
    for p in paths:
        if p is None:
            continue
        for n in p.nodes:
            nodes.setdefault(n.element_id, _node_json(n))
        for r in p.relationships:
            edges.setdefault(r.element_id, _rel_json(r))
    return {"nodes": list(nodes.values()), "edges": list(edges.values())}


def _label_clause(alias: str = "n") -> str:
    return f"($label = '' OR $label IN labels({alias}))"


def overview(conns, datasource: str) -> dict:
    driver = _driver(conns, datasource)
    try:
        with driver.session() as s:
            labels = [{"label": r["label"], "count": r["c"]} for r in s.run(
                "MATCH (n) UNWIND labels(n) AS label RETURN label, count(*) AS c ORDER BY c DESC, label")]
            rels = [{"type": r["t"], "count": r["c"]} for r in s.run(
                "MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c ORDER BY c DESC, t")]
            total = s.run("MATCH (n) RETURN count(n) AS nodes").single()
            rel_total = s.run("MATCH ()-[r]->() RETURN count(r) AS rels").single()
            try:
                version = s.run(
                    "CALL dbms.components() YIELD name, versions, edition RETURN versions[0] AS v, edition").single()
            except Exception:  # noqa: BLE001
                version = None
        return {
            "nodes": total["nodes"] if total else 0,
            "relationships": rel_total["rels"] if rel_total else 0,
            "labels": labels,
            "relationship_types": rels,
            "version": (version["v"] + " · " + (version["edition"] or "")) if version else None,
        }
    except GraphMineError:
        raise
    except Exception as e:  # noqa: BLE001
        raise GraphMineError("graph.query_failed", f"读取图概览失败: {_err(e)}") from None
    finally:
        driver.close()


def search(conns, datasource: str, label: str = "", keyword: str = "", limit: int = 20) -> dict:
    limit = _clamp(limit, 1, 200, 20)
    driver = _driver(conns, datasource)
    try:
        with driver.session() as s:
            rows = list(s.run(
                "MATCH (n) "
                f"WHERE {_label_clause()} AND ($kw = '' OR any(k IN keys(n) "
                "WHERE toLower(toString(n[k])) CONTAINS toLower($kw))) "
                "RETURN n ORDER BY labels(n)[0], coalesce(n.name, n.code, '') LIMIT $limit",
                label=label or "", kw=keyword or "", limit=limit))
        return {"items": [_node_json(r["n"]) for r in rows]}
    except GraphMineError:
        raise
    except Exception as e:  # noqa: BLE001
        raise GraphMineError("graph.query_failed", f"检索实体失败: {_err(e)}") from None
    finally:
        driver.close()


def neighbors(conns, datasource: str, node_id: str, depth: int = 1, limit: int = 300, rel_type: str = "") -> dict:
    depth = _clamp(depth, 1, 3, 1)
    limit = _clamp(limit, 1, MAX_LIMIT, 300)
    driver = _driver(conns, datasource)
    try:
        with driver.session() as s:
            root = s.run("MATCH (n) WHERE elementId(n) = $node_id RETURN n", node_id=node_id).single()
            if root is None:
                raise GraphMineError("graph.node_not_found", "节点不存在或已被删除")
            rows = list(s.run(
                "MATCH (n) WHERE elementId(n) = $node_id "
                f"MATCH p=(n)-[*1..{depth}]-(m) "
                "WHERE $rel_type = '' OR all(edge IN relationships(p) WHERE type(edge) = $rel_type) "
                "RETURN p LIMIT $limit", node_id=node_id, rel_type=rel_type or "", limit=limit + 1))
            totals = _totals(s)
        out = {"root": _node_json(root["n"]), **_collect_paths([r["p"] for r in rows[:limit]])}
        out["graph_nodes"] = totals["total_nodes"]
        out["graph_relationships"] = totals["total_relationships"]
        out["scanned_nodes"] = len(out["nodes"])
        out["scanned_edges"] = len(out["edges"])
        if not out["nodes"]:
            out["nodes"] = [out["root"]]
            out["scanned_nodes"] = 1
        out["rel_type"] = rel_type or ""
        out["depth"] = depth
        out["sampled"] = len(out["nodes"]) < totals["total_nodes"]
        out["truncated"] = len(rows) > limit
        return out
    except GraphMineError:
        raise
    except Exception as e:  # noqa: BLE001
        raise GraphMineError("graph.query_failed", f"展开邻居失败: {_err(e)}") from None
    finally:
        driver.close()


def _totals(s) -> dict:
    """图的真实总量, 用于披露“本次是在全图还是采样子图上算的”。"""
    nodes = s.run("MATCH (n) RETURN count(n) AS c").single()
    rels = s.run("MATCH ()-[r]->() RETURN count(r) AS c").single()
    return {"total_nodes": nodes["c"] if nodes else 0,
            "total_relationships": rels["c"] if rels else 0}


def shortest_path(conns, datasource: str, from_id: str, to_id: str, max_depth: int = 10) -> dict:
    """在 Neo4j 只读快照上做受控 BFS，避免高连接图上的变长模式路径爆炸。

    Neo4j ``shortestPath((a)-[*..N]-(b))`` 在高连接度图上可能先枚举大量候选路径；
    即使客户端超时，服务端事务仍会继续占用数据库。当前图规模受 ``MAX_LIMIT`` 约束，
    因而一次性读取节点和关系后用 NetworkX BFS 能给出相同的无权最短路径语义，同时
    明确执行上限、最大深度和实际扫描规模。
    """
    max_depth = _clamp(max_depth, 1, 10, 10)
    driver = _driver(conns, datasource)
    started = time.time()
    try:
        with driver.session() as s:
            nodes, edges = _export_subgraph(s, "", MAX_LIMIT)
            totals = _totals(s)
        by_id = {node["id"]: node for node in nodes}
        if from_id not in by_id or to_id not in by_id:
            raise GraphMineError("graph.node_not_found", "起点或终点不存在，或超出受控扫描范围")
        try:
            import networkx as nx
        except ImportError:
            raise GraphMineError("graph.networkx_missing", "最短路径分析依赖 networkx: pip install networkx") from None
        graph = nx.Graph()
        graph.add_nodes_from(by_id)
        edge_by_pair: dict[frozenset[str], dict] = {}
        for edge in edges:
            pair = frozenset((edge["source"], edge["target"]))
            edge_by_pair.setdefault(pair, edge)
            graph.add_edge(edge["source"], edge["target"])
        try:
            node_ids = nx.shortest_path(graph, from_id, to_id)
        except nx.NetworkXNoPath:
            node_ids = []
        length = len(node_ids) - 1 if node_ids else 0
        if not node_ids or length > max_depth:
            return {"found": False, "nodes": [], "edges": [], "length": 0,
                    "graph_nodes": totals["total_nodes"],
                    "graph_relationships": totals["total_relationships"],
                    "scanned_nodes": len(nodes), "scanned_edges": len(edges),
                    "algorithm": "networkx-bfs", "elapsed_ms": int((time.time() - started) * 1000),
                    "message": f"在最大深度 {max_depth} 跳内没有连通路径"}
        path_edges = [edge_by_pair[frozenset((a, b))] for a, b in zip(node_ids, node_ids[1:])]
        return {"found": True, "nodes": [by_id[node_id] for node_id in node_ids], "edges": path_edges,
                "length": length, "max_depth": max_depth,
                "graph_nodes": totals["total_nodes"],
                "graph_relationships": totals["total_relationships"],
                "scanned_nodes": len(nodes), "scanned_edges": len(edges),
                "algorithm": "networkx-bfs", "elapsed_ms": int((time.time() - started) * 1000)}
    except GraphMineError:
        raise
    except Exception as e:  # noqa: BLE001
        raise GraphMineError("graph.query_failed", f"最短路径查询失败: {_err(e)}") from None
    finally:
        driver.close()


def all_simple_paths(conns, datasource: str, from_id: str, to_id: str,
                     max_depth: int = 6, max_paths: int = 20) -> dict:
    """枚举两点之间的全部简单路径 (节点不重复), 深度与条数都有上限并显式披露。

    Neo4j 的变长模式只保证“关系不重复”, 节点仍可能绕回, 因此这里导出起点 max_depth 跳
    内的无向子图, 用 NetworkX 做严格的不重复节点枚举; 子图与条数任一触顶都会计入截断标记。
    """
    max_depth = _clamp(max_depth, 1, 8, 6)
    max_paths = _clamp(max_paths, 1, 200, 20)
    driver = _driver(conns, datasource)
    started = time.time()
    try:
        with driver.session() as s:
            for role, nid in (("起点", from_id), ("终点", to_id)):
                hit = s.run("MATCH (n) WHERE elementId(n) = $node_id RETURN n", node_id=nid).single()
                if hit is None:
                    raise GraphMineError("graph.node_not_found", f"{role}节点不存在或已被删除")
            rows = list(s.run(
                "MATCH (a) WHERE elementId(a) = $from "
                f"MATCH p = (a)-[*0..{max_depth}]-(m) RETURN p LIMIT $limit",
                {"from": from_id, "limit": MAX_LIMIT}))
            totals = _totals(s)
        scope_limited = len(rows) >= MAX_LIMIT
        collected = _collect_paths([r["p"] for r in rows])
        by_id = {n["id"]: n for n in collected["nodes"]}
        if to_id not in by_id:
            return {"found": False, "paths": [], "path_count": 0, "max_depth": max_depth,
                    "max_paths": max_paths, "graph_nodes": totals["total_nodes"],
                    "graph_relationships": totals["total_relationships"],
                    "scanned_nodes": len(by_id), "scanned_edges": len(collected["edges"]),
                    "sampled": scope_limited,
                    "reachable_nodes": len(by_id), "elapsed_ms": int((time.time() - started) * 1000),
                    "message": f"起点 {max_depth} 跳内不可达终点"}
        try:
            import networkx as nx
        except ImportError:
            raise GraphMineError("graph.networkx_missing", "全路径枚举依赖 networkx: pip install networkx") from None
        g = nx.Graph()
        g.add_nodes_from(by_id)
        for e in collected["edges"]:
            if e["source"] in by_id and e["target"] in by_id:
                g.add_edge(e["source"], e["target"])
        paths: list[dict] = []
        truncated = False
        for node_ids in nx.all_simple_paths(g, from_id, to_id, cutoff=max_depth):
            if len(paths) >= max_paths:
                truncated = True
                break
            chain = [by_id[nid] for nid in node_ids]
            paths.append({"nodes": chain, "names": [c["name"] for c in chain], "length": len(chain) - 1})
        lengths = sorted({p["length"] for p in paths})
        order: list[str] = []
        for p in paths:
            for c in p["nodes"]:
                if c["id"] not in order:
                    order.append(c["id"])
        pairs = {frozenset((a["id"], b["id"])) for p in paths for a, b in zip(p["nodes"], p["nodes"][1:])}
        return {"found": bool(paths), "paths": paths, "path_count": len(paths),
                "nodes": [by_id[i] for i in order],
                "edges": [e for e in collected["edges"] if frozenset((e["source"], e["target"])) in pairs],
                "truncated": truncated or scope_limited, "hop_spread": lengths,
                "max_depth": max_depth, "max_paths": max_paths,
                "graph_nodes": totals["total_nodes"],
                "graph_relationships": totals["total_relationships"],
                "scanned_nodes": len(by_id), "scanned_edges": len(collected["edges"]),
                "sampled": scope_limited,
                "reachable_nodes": len(by_id),
                "elapsed_ms": int((time.time() - started) * 1000)}
    except GraphMineError:
        raise
    except Exception as e:  # noqa: BLE001
        raise GraphMineError("graph.query_failed", f"全部简单路径枚举失败: {_err(e)}") from None
    finally:
        driver.close()


def _export_subgraph(s, label: str, limit: int):
    nodes = [_node_json(r["n"]) for r in s.run(
        "MATCH (n) " + f"WHERE {_label_clause()} " + "RETURN n ORDER BY elementId(n) LIMIT $limit", label=label or "", limit=limit)]
    ids = [n["id"] for n in nodes]
    if not ids:
        return nodes, []
    rows = s.run(
        "MATCH (a)-[r]->(b) WHERE elementId(a) IN $ids AND elementId(b) IN $ids RETURN r ORDER BY elementId(r)", ids=ids)
    edges = [_rel_json(r["r"]) for r in rows]
    return nodes, edges


def communities(conns, datasource: str, label: str = "", limit: int = 600, min_size: int = 2) -> dict:
    limit = _clamp(limit, 10, MAX_LIMIT, 600)
    min_size = _clamp(min_size, 1, 100, 2)
    driver = _driver(conns, datasource)
    started = time.time()
    try:
        with driver.session() as s:
            nodes, edges = _export_subgraph(s, label, limit)
            totals = _totals(s)
            eligible = (s.run("MATCH (n) WHERE $label IN labels(n) RETURN count(n) AS n", label=label).single()["n"]
                        if label else totals["total_nodes"])
        if not nodes:
            raise GraphMineError("graph.empty", "没有可分析的节点")
        try:
            import networkx as nx
        except ImportError:
            raise GraphMineError("graph.networkx_missing", "社区发现依赖 networkx: pip install networkx") from None
        g = nx.Graph()
        for n in nodes:
            g.add_node(n["id"])
        for e in edges:
            if e["source"] in g and e["target"] in g:
                g.add_edge(e["source"], e["target"])
        partition = nx.community.louvain_communities(g, seed=42) if g.number_of_edges() else [{n} for n in g]
        parts = sorted((p for p in partition if len(p) >= min_size), key=lambda p: (-len(p), min(p)))
        modularity = float(nx.community.modularity(g, partition)) if g.number_of_edges() else 0.0
        by_id = {n["id"]: n for n in nodes}
        out = []
        for idx, part in enumerate(parts):
            members = [by_id[i] for i in sorted(part)]
            counts: dict[str, int] = {}
            for m in members:
                counts[m["label"]] = counts.get(m["label"], 0) + 1
            top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
            out.append({
                "id": idx,
                "size": len(part),
                "labels": [{"label": k, "count": v} for k, v in top],
                "name": (top[0][0] if top else "社区") + f" · {len(part)} 节点",
                "members": [{"id": m["id"], "name": m["name"], "label": m["label"]} for m in members[:8]],
            })
        assignment = {}
        for idx, part in enumerate(parts):
            for node_id in part:
                assignment[node_id] = idx
        return {
            "algorithm": "networkx-louvain", "seed": 42,
            "excluded_nodes": len(nodes) - len(assignment),
            "modularity": round(modularity, 4),
            "elapsed_ms": int((time.time() - started) * 1000),
            "communities": out,
            "assignment": assignment,
            "nodes": nodes,
            "edges": edges,
            "graph_nodes": totals["total_nodes"],
            "graph_relationships": totals["total_relationships"],
            "scanned_nodes": len(nodes),
            "scanned_edges": len(edges),
            "scope_limit": limit,
            "label_filter": label or "",
            "eligible_nodes": eligible, "sampled": len(nodes) < eligible,
        }
    except GraphMineError:
        raise
    except Exception as e:  # noqa: BLE001
        raise GraphMineError("graph.query_failed", f"社区发现失败: {_err(e)}") from None
    finally:
        driver.close()


def _infer_cardinality(rel: dict) -> tuple[str, str]:
    """由真实端点度数推断基数约束, 将依据一并返回 —— 可辩护, 不靠猜。

    max_out = 单个源节点最多连几个目标, max_in = 单个目标节点最多被几个源连。
    """
    out, inc = rel.get("max_out") or 0, rel.get("max_in") or 0
    why = (f"依据真实度数: 源节点最大出度 {out} (平均 {rel.get('avg_out')}), "
           f"目标节点最大入度 {inc} (平均 {rel.get('avg_in')}), 共 {rel.get('count')} 条边")
    if out <= 0 or inc <= 0:
        return "many_to_many", why + "; 度数缺失, 按多对多保守处理"
    if out <= 1 and inc > 1:
        return "many_to_one", why
    if inc <= 1 and out > 1:
        return "one_to_many", why
    if out <= 1 and inc <= 1:
        return "one_to_one", why
    return "many_to_many", why


def _label_profiles(s, labels: list[str]) -> list[dict]:
    """取每个标签的节点规模与属性字段样本, 供本体回写生成维度。"""
    if not labels:
        return []
    rows = list(s.run(
        "UNWIND $labels AS l MATCH (n) WHERE l IN labels(n) "
        "WITH l, count(n) AS node_count, collect(n)[0..3] AS samples RETURN l, node_count, samples",
        {"labels": labels}))
    out = []
    for r in rows:
        keys: dict[str, Any] = {}
        for node in (r["samples"] or []):
            for k, v in dict(node).items():
                if k not in keys and v is not None:
                    keys[k] = _val(v)
        out.append({"label": r["l"], "nodes": r["node_count"],
                    "properties": [{"key": k, "sample": v} for k, v in list(keys.items())[:12]]})
    return sorted(out, key=lambda p: -p["nodes"])


def _degrees(s, direction: str) -> dict:
    """按 (源标签, 关系类型, 目标标签) 统计端点最大/平均度数。direction 取 "out" 或 "in"。"""
    if direction == "out":
        q = ("MATCH (a)-[r]->(b) WITH labels(a)[0] AS fl, type(r) AS t, labels(b)[0] AS tl, a, "
             "count(DISTINCT b) AS deg WITH fl, t, tl, count(*) AS nodes, max(deg) AS mx, avg(deg) AS av "
             "RETURN fl, t, tl, nodes, mx, av")
    else:
        q = ("MATCH (a)-[r]->(b) WITH labels(a)[0] AS fl, type(r) AS t, labels(b)[0] AS tl, b, "
             "count(DISTINCT a) AS deg WITH fl, t, tl, count(*) AS nodes, max(deg) AS mx, avg(deg) AS av "
             "RETURN fl, t, tl, nodes, mx, av")
    return {(r["fl"], r["t"], r["tl"]): (r["nodes"], r["mx"], round(float(r["av"]), 2)) for r in s.run(q)}


def relationship_patterns(conns, datasource: str, limit: int = 200) -> dict:
    """发现图里的关系模式: (源标签)-[关系类型]->(目标标签) 及出现次数与样本节点。

    这是“新发现的关系”的原始素材 —— 本体回写需要的不是某一条边, 而是这种结构级模式,
    外加真实端点度数 (最大出/入度), 用来推断 cardinality 而不是拍脑袋。
    """
    limit = _clamp(limit, 1, 1000, 200)
    driver = _driver(conns, datasource)
    started = time.time()
    try:
        with driver.session() as s:
            rows = list(s.run(
                "MATCH (a)-[r]->(b) WHERE size(labels(a)) > 0 AND size(labels(b)) > 0 "
                "WITH labels(a)[0] AS fl, type(r) AS t, labels(b)[0] AS tl, a, b "
                "WITH fl, t, tl, count(*) AS c, count(DISTINCT a) AS src, count(DISTINCT b) AS dst, "
                "head(collect(a)) AS fa, head(collect(b)) AS tb "
                "RETURN fl, t, tl, c, src, dst, elementId(fa) AS from_id, "
                "coalesce(fa.name, fa.code, fa.title, '') AS from_name, "
                "elementId(tb) AS to_id, coalesce(tb.name, tb.code, tb.title, '') AS to_name "
                "ORDER BY c DESC, fl, t, tl LIMIT $limit",
                {"limit": limit}))
            out_deg, in_deg = _degrees(s, "out"), _degrees(s, "in")
            totals = _totals(s)
            relations = []
            for r in rows:
                key = (r["fl"], r["t"], r["tl"])
                rel = {"from_label": r["fl"], "rel_type": r["t"], "to_label": r["tl"],
                       "count": r["c"], "distinct_src": r["src"], "distinct_dst": r["dst"],
                       "max_out": (out_deg.get(key) or (0, 0, 0))[1], "avg_out": (out_deg.get(key) or (0, 0, 0))[2],
                       "max_in": (in_deg.get(key) or (0, 0, 0))[1], "avg_in": (in_deg.get(key) or (0, 0, 0))[2]}
                cardinality, why = _infer_cardinality(rel)
                rel["cardinality"], rel["cardinality_reason"] = cardinality, why
                rel["sample"] = {"from_id": r["from_id"], "from_name": r["from_name"] or r["from_id"],
                                 "to_id": r["to_id"], "to_name": r["to_name"] or r["to_id"]}
                relations.append(rel)
            labels = sorted({l for r in rows for l in (r["fl"], r["tl"])})
            profiles = _label_profiles(s, labels)
        return {"patterns": relations, "pattern_count": len(relations),
                "label_profiles": profiles,
                "graph_nodes": totals["total_nodes"], "graph_relationships": totals["total_relationships"],
                "truncated": len(relations) >= limit,
                "elapsed_ms": int((time.time() - started) * 1000)}
    except GraphMineError:
        raise
    except Exception as e:  # noqa: BLE001
        raise GraphMineError("graph.query_failed", f"关系模式发现失败: {_err(e)}") from None
    finally:
        driver.close()


def _strip_literals(q: str) -> str:
    return re.sub(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`", " ", q)

def run_cypher(conns, datasource: str, cypher: str, params: Optional[dict] = None, limit: int = 200) -> dict:
    text = (cypher or "").strip().rstrip(";").strip()
    if not text:
        raise GraphMineError("graph.cypher_empty", "请输入 Cypher")
    stripped = _strip_literals(text)
    if ";" in stripped:
        raise GraphMineError("graph.cypher_multi", "一次只能执行一条 Cypher 语句")
    if WRITE_KEYWORDS.search(stripped):
        raise GraphMineError("graph.cypher_readonly", "只允许只读 Cypher (MATCH/WITH/RETURN), 不允许写入或调用非 db/gds 过程")
    limit = _clamp(limit, 1, 1000, 200)
    driver = _driver(conns, datasource)
    started = time.time()
    try:
        with driver.session() as s:
            result = s.run(text, params or {}, timeout=30)
            columns = list(result.keys())
            rows = []
            truncated = False
            for rec in result:
                if len(rows) >= limit:
                    truncated = True
                    break
                rows.append([_val(rec[c]) for c in columns])
        return {"columns": columns, "rows": rows, "row_count": len(rows), "truncated": truncated,
                "elapsed_ms": int((time.time() - started) * 1000), "cypher": text}
    except GraphMineError:
        raise
    except Exception as e:  # noqa: BLE001
        raise GraphMineError("graph.query_failed", f"执行 Cypher 失败: {_err(e)}") from None
    finally:
        driver.close()
