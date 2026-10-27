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


def neighbors(conns, datasource: str, node_id: str, depth: int = 1, limit: int = 300) -> dict:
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
                f"MATCH p=(n)-[*1..{depth}]-(m) RETURN p LIMIT $limit",
                node_id=node_id, limit=limit))
        return {"root": _node_json(root["n"]), **_collect_paths([r["p"] for r in rows])}
    except GraphMineError:
        raise
    except Exception as e:  # noqa: BLE001
        raise GraphMineError("graph.query_failed", f"展开邻居失败: {_err(e)}") from None
    finally:
        driver.close()


def shortest_path(conns, datasource: str, from_id: str, to_id: str, max_depth: int = 10) -> dict:
    max_depth = _clamp(max_depth, 1, 10, 10)
    driver = _driver(conns, datasource)
    try:
        with driver.session() as s:
            row = s.run(
                "MATCH (a) WHERE elementId(a) = $from "
                "MATCH (b) WHERE elementId(b) = $to "
                f"MATCH p = shortestPath((a)-[*..{max_depth}]-(b)) RETURN p LIMIT 1",
                {"from": from_id, "to": to_id}).single()
        if row is None:
            return {"found": False, "nodes": [], "edges": [], "length": 0}
        out = _collect_paths([row["p"]])
        return {"found": True, **out, "length": len(out["edges"])}
    except GraphMineError:
        raise
    except Exception as e:  # noqa: BLE001
        raise GraphMineError("graph.query_failed", f"最短路径查询失败: {_err(e)}") from None
    finally:
        driver.close()


def _export_subgraph(s, label: str, limit: int):
    nodes = [_node_json(r["n"]) for r in s.run(
        "MATCH (n) " + f"WHERE {_label_clause()} " + "RETURN n LIMIT $limit", label=label or "", limit=limit)]
    ids = [n["id"] for n in nodes]
    if not ids:
        return nodes, []
    rows = s.run(
        "MATCH (a)-[r]->(b) WHERE elementId(a) IN $ids AND elementId(b) IN $ids RETURN r", ids=ids)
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
        parts = [c for c in nx.community.louvain_communities(g, seed=42) if len(c) >= min_size]
        if not parts:
            raise GraphMineError("graph.no_communities", "在当前子图上没有发现规模达标的社区")
        modularity = float(nx.community.modularity(g, parts)) if g.number_of_edges() else 0.0
        by_id = {n["id"]: n for n in nodes}
        out = []
        for idx, part in enumerate(sorted(parts, key=len, reverse=True)):
            members = [by_id[i] for i in part if i in by_id]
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
        for idx, part in enumerate(sorted(parts, key=len, reverse=True)):
            for node_id in part:
                assignment[node_id] = idx
        return {
            "algorithm": "networkx-louvain",
            "modularity": round(modularity, 4),
            "elapsed_ms": int((time.time() - started) * 1000),
            "communities": out,
            "assignment": assignment,
            "nodes": nodes,
            "edges": edges,
        }
    except GraphMineError:
        raise
    except Exception as e:  # noqa: BLE001
        raise GraphMineError("graph.query_failed", f"社区发现失败: {_err(e)}") from None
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
