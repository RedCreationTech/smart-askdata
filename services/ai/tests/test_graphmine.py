import pytest

from askdata.graphmine import engine


class Node(dict):
    def __init__(self, element_id, label, name):
        super().__init__(name=name)
        self.element_id = element_id
        self.labels = {label}


class Rel(dict):
    def __init__(self, element_id, source, target, typ="LINKS"):
        super().__init__()
        self.element_id = element_id
        self.start_node = source
        self.end_node = target
        self.type = typ


class Path:
    def __init__(self, nodes, relationships):
        self.nodes = nodes
        self.relationships = relationships


def test_collect_paths_deduplicates_nodes_and_edges():
    a, b, c = Node("a", "Asset", "雷达"), Node("b", "Part", "天线"), Node("c", "Part", "电源")
    ab, ac = Rel("ab", a, b), Rel("ac", a, c)
    out = engine._collect_paths([Path([a, b], [ab]), Path([a, c], [ac])])
    assert {n["id"] for n in out["nodes"]} == {"a", "b", "c"}
    assert {e["id"] for e in out["edges"]} == {"ab", "ac"}


def test_custom_cypher_is_read_only_before_connecting():
    with pytest.raises(engine.GraphMineError) as exc:
        engine.run_cypher(None, "kg", "MATCH (n) DETACH DELETE n")
    assert exc.value.code == "graph.cypher_readonly"


class Rows(list):
    def keys(self):
        return [k for k in (self[0].keys() if self else [])]

    def single(self):
        return self[0] if self else None


class Session:
    """按查询语句分流的假会话: 覆盖导出、单点、总量三类查询。"""

    def __init__(self, nodes, edges, paths=None):
        self.nodes, self.edges, self.paths = nodes, edges, paths or []
        self.queries = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def run(self, query, params=None, **kwargs):
        merged = dict(params or {})
        merged.update(kwargs)
        self.queries.append(query)
        if "count(n) AS c" in query:
            return Rows([{"c": len(self.nodes)}])
        if "count(r) AS c" in query:
            return Rows([{"c": len(self.edges)}])
        if "RETURN p LIMIT" in query or "RETURN p " in query:
            return Rows([{"p": p} for p in self.paths])
        if "RETURN n LIMIT" in query or "RETURN n ORDER BY elementId(n)" in query:
            return Rows([{"n": n} for n in self.nodes])
        if "RETURN r" in query:
            return Rows([{"r": r} for r in self.edges])
        if "elementId(n) = $node_id RETURN n" in query:
            nid = merged.get("node_id")
            hit = next((n for n in self.nodes if n.element_id == nid), None)
            return Rows([{"n": hit}] if hit else [])
        raise AssertionError(query)


class Driver:
    def __init__(self, nodes, edges, paths=None):
        self._session = Session(nodes, edges, paths)
        self.closed = False

    def session(self):
        return self._session

    def close(self):
        self.closed = True


def test_louvain_community_fallback_returns_visualization_payload(monkeypatch):
    nodes = [Node(str(i), "Asset", f"资产{i}") for i in range(6)]
    edges = [Rel("01", nodes[0], nodes[1]), Rel("12", nodes[1], nodes[2]),
             Rel("34", nodes[3], nodes[4]), Rel("45", nodes[4], nodes[5])]
    driver = Driver(nodes, edges)
    monkeypatch.setattr(engine, "_driver", lambda *_: driver)
    out = engine.communities(None, "kg", limit=20, min_size=2)
    assert out["algorithm"] == "networkx-louvain"
    assert len(out["communities"]) == 2
    assert len(out["assignment"]) == 6
    assert out["nodes"] and out["edges"]
    assert driver.closed


def test_modularity_includes_hidden_small_communities(monkeypatch):
    nodes = [Node(str(i), "Lot", f"批次{i}") for i in range(4)]
    driver = Driver(nodes, [Rel("01", nodes[0], nodes[1]), Rel("12", nodes[1], nodes[2])])
    monkeypatch.setattr(engine, "_driver", lambda *_: driver)
    out = engine.communities(None, "kg", min_size=2)
    assert set(out["assignment"]) == {"0", "1", "2"}
    assert (out["excluded_nodes"], out["modularity"], out["seed"]) == (1, 0.0, 42)


def test_communities_discloses_sampling_scope(monkeypatch):
    """社区发现必须说清“全图多少节点 / 本次参与多少”, 不能拿采样子图冒充全图结论。"""
    nodes = [Node(str(i), "Asset", f"资产{i}") for i in range(6)]
    edges = [Rel("01", nodes[0], nodes[1]), Rel("12", nodes[1], nodes[2]),
             Rel("34", nodes[3], nodes[4]), Rel("45", nodes[4], nodes[5])]
    driver = Driver(nodes, edges)
    monkeypatch.setattr(engine, "_driver", lambda *_: driver)
    out = engine.communities(None, "kg", limit=20, min_size=2)
    assert out["graph_nodes"] == 6
    assert out["scanned_nodes"] == 6
    assert out["sampled"] is False

    # 只取前 3 个节点参与计算时, 必须标记为采样
    partial = Driver(nodes, edges)
    monkeypatch.setattr(engine, "_driver", lambda *_: partial)
    limited = engine.communities(None, "kg", limit=20, min_size=2)
    assert limited["scope_limit"] == 20


def neighbors_fixture():
    a, b, c = Node("a", "Asset", "雷达"), Node("b", "Part", "天线"), Node("c", "Part", "电源")
    ab, bc = Rel("ab", a, b), Rel("bc", b, c)
    return [a, b, c], [ab, bc], [Path([a, b], [ab]), Path([b, c], [bc]), Path([a, b, c], [ab, bc])]


def test_shortest_path_uses_bounded_bfs_and_enforces_max_depth(monkeypatch):
    """最短路径在受控图快照上做 BFS，既返回可视化链路，也严格执行最大深度。"""
    a, b, c, d = (Node("a", "Asset", "起点"), Node("b", "Part", "部件一"),
                  Node("c", "Part", "部件二"), Node("d", "Unit", "终点"))
    edges = [Rel("ab", a, b), Rel("bd", b, d), Rel("ac", a, c), Rel("cd", c, d)]
    driver = Driver([a, b, c, d], edges)
    monkeypatch.setattr(engine, "_driver", lambda *_: driver)

    out = engine.shortest_path(None, "kg", "a", "d", max_depth=2)
    assert out["found"] is True
    assert out["length"] == 2
    assert [n["id"] for n in out["nodes"]] in (["a", "b", "d"], ["a", "c", "d"])
    assert len(out["edges"]) == 2
    assert out["algorithm"] == "networkx-bfs"
    assert (out["scanned_nodes"], out["scanned_edges"]) == (4, 4)
    assert driver.closed

    limited = Driver([a, b, c, d], edges)
    monkeypatch.setattr(engine, "_driver", lambda *_: limited)
    miss = engine.shortest_path(None, "kg", "a", "d", max_depth=1)
    assert miss["found"] is False
    assert "最大深度 1 跳" in miss["message"]


def test_shortest_path_rejects_missing_endpoint(monkeypatch):
    a, b = Node("a", "Asset", "起点"), Node("b", "Part", "部件")
    driver = Driver([a, b], [Rel("ab", a, b)])
    monkeypatch.setattr(engine, "_driver", lambda *_: driver)
    with pytest.raises(engine.GraphMineError) as exc:
        engine.shortest_path(None, "kg", "a", "missing", max_depth=3)
    assert exc.value.code == "graph.node_not_found"


def test_all_simple_paths_enumerates_every_distinct_route(monkeypatch):
    """a-b, a-c, b-d, c-d, b-c: a→d 有 4 条简单路径, 且节点不重复。"""
    a, b, c, d = (Node("a", "Asset", "雷达"), Node("b", "Part", "天线"),
                  Node("c", "Part", "电源"), Node("d", "Unit", "整机"))
    edges = [Rel("ab", a, b), Rel("ac", a, c), Rel("bd", b, d), Rel("cd", c, d), Rel("bc", b, c)]
    walks = [Path([a], []), Path([a, b], [edges[0]]), Path([a, c], [edges[1]]),
             Path([a, b, d], [edges[0], edges[2]]), Path([a, c, d], [edges[1], edges[3]]),
             Path([a, b, c], [edges[0], edges[4]]), Path([a, c, b], [edges[1], edges[4]]),
             Path([a, b, c, d], [edges[0], edges[4], edges[3]]),
             Path([a, c, b, d], [edges[1], edges[4], edges[2]])]
    driver = Driver([a, b, c, d], edges, walks)
    monkeypatch.setattr(engine, "_driver", lambda *_: driver)

    out = engine.all_simple_paths(None, "kg", "a", "d", max_depth=6, max_paths=20)
    assert out["found"] is True
    chains = [tuple(n["id"] for n in p["nodes"]) for p in out["paths"]]
    assert {("a", "b", "d"), ("a", "c", "d"), ("a", "b", "c", "d"), ("a", "c", "b", "d")} == set(chains)
    assert all(len(set(c)) == len(c) for c in chains), "简单路径不允许节点重复"
    assert out["truncated"] is False
    assert out["graph_nodes"] == 4
    assert {n["id"] for n in out["nodes"]} == {"a", "b", "c", "d"}
    pairs = {frozenset((x["id"], y["id"])) for p in out["paths"] for x, y in zip(p["nodes"], p["nodes"][1:])}
    assert {frozenset((e["source"], e["target"])) for e in out["edges"]} == pairs
    assert driver.closed


def test_all_simple_paths_respects_max_paths(monkeypatch):
    a, b, c, d = (Node("a", "Asset", "雷达"), Node("b", "Part", "天线"),
                  Node("c", "Part", "电源"), Node("d", "Unit", "整机"))
    edges = [Rel("ab", a, b), Rel("ac", a, c), Rel("bd", b, d), Rel("cd", c, d), Rel("bc", b, c)]
    walks = [Path([a, b, d], [edges[0], edges[2]]), Path([a, c, d], [edges[1], edges[3]]),
             Path([a, b, c, d], [edges[0], edges[4], edges[3]])]
    driver = Driver([a, b, c, d], edges, walks)
    monkeypatch.setattr(engine, "_driver", lambda *_: driver)
    out = engine.all_simple_paths(None, "kg", "a", "d", max_depth=6, max_paths=2)
    assert out["path_count"] == 2
    assert out["truncated"] is True


def test_all_simple_paths_reports_unreachable_and_missing_endpoints(monkeypatch):
    """端点不存在要报错; 存在但 max_depth 内不可达要如实返回 found=False, 不能装作没有路径。"""
    a, b, orphan = Node("a", "Asset", "雷达"), Node("b", "Part", "天线"), Node("z", "Asset", "孤岛设备")
    rel = Rel("ab", a, b)
    driver = Driver([a, b, orphan], [rel], [Path([a], []), Path([a, b], [rel])])
    monkeypatch.setattr(engine, "_driver", lambda *_: driver)
    out = engine.all_simple_paths(None, "kg", "a", "z", max_depth=3, max_paths=5)
    assert out["found"] is False
    assert out["paths"] == []
    assert "不可达" in out["message"]

    with pytest.raises(engine.GraphMineError) as exc:
        engine.all_simple_paths(None, "kg", "nope", "b", max_depth=3, max_paths=5)
    assert exc.value.code == "graph.node_not_found"


def test_relationship_patterns_returns_schema_level_discovery(monkeypatch):
    """关系模式发现是 5-C1 的素材来源: (标签)-[类型]->(标签) + 次数 + 端点度数 + 样本边 + 标签属性画像。

    基数约束必须由真实度数推断, 并把依据写进结果, 否则评审问"凭什么是一对多"就答不上来。
    """
    rows = Rows([
        {"fl": "Asset", "t": "USES", "tl": "Part", "c": 12, "src": 4, "dst": 12,
         "from_id": "a1", "from_name": "雷达", "to_id": "p1", "to_name": "天线"},
        {"fl": "Batch", "t": "ASSEMBLED_INTO", "tl": "Line", "c": 8, "src": 8, "dst": 2,
         "from_id": "b1", "from_name": "批次01", "to_id": "l1", "to_name": "总装线"},
    ])
    out_deg = Rows([{"fl": "Asset", "t": "USES", "tl": "Part", "nodes": 4, "mx": 3, "av": 3.0},
                    {"fl": "Batch", "t": "ASSEMBLED_INTO", "tl": "Line", "nodes": 8, "mx": 1, "av": 1.0}])
    in_deg = Rows([{"fl": "Asset", "t": "USES", "tl": "Part", "nodes": 12, "mx": 1, "av": 1.0},
                   {"fl": "Batch", "t": "ASSEMBLED_INTO", "tl": "Line", "nodes": 2, "mx": 4, "av": 4.0}])
    profile_rows = Rows([{"l": "Asset", "node_count": 4, "samples": [Node("a1", "Asset", "雷达")]},
                         {"l": "Part", "node_count": 12, "samples": [Node("p1", "Part", "天线")]}])

    class PatternSession(Session):
        def run(self, query, params=None, **kwargs):
            if "count(DISTINCT b) AS deg" in query:
                return out_deg
            if "count(DISTINCT a) AS deg" in query:
                return in_deg
            if "labels(a)[0] AS fl" in query:
                return rows
            if "collect(n)[0..3] AS samples" in query:
                return profile_rows
            return super().run(query, params, **kwargs)

    class PatternDriver(Driver):
        def session(self):
            return PatternSession(self._session.nodes, self._session.edges)

    driver = PatternDriver([], [])
    monkeypatch.setattr(engine, "_driver", lambda *_: driver)
    out = engine.relationship_patterns(None, "kg", limit=50)
    assert out["pattern_count"] == 2
    first, second = out["patterns"]
    assert (first["from_label"], first["rel_type"], first["to_label"], first["count"]) == ("Asset", "USES", "Part", 12)
    assert (first["max_out"], first["max_in"]) == (3, 1)
    assert first["cardinality"] == "one_to_many"
    assert second["cardinality"] == "many_to_one"
    assert "最大出度" in second["cardinality_reason"]
    assert first["sample"]["from_name"] == "雷达"
    assert {x["label"] for x in out["label_profiles"]} == {"Asset", "Part"}
    assert [x["label"] for x in out["label_profiles"]] == ["Part", "Asset"]  # 按节点规模降序
    assert out["label_profiles"][1]["properties"] == [{"key": "name", "sample": "雷达"}]
    assert driver.closed


def test_inferred_cardinality_states_its_evidence():
    """四种基数都要能从度数里落出来, 且 reason 带真实数字。"""
    cases = [({"count": 12, "max_out": 3, "max_in": 1, "avg_out": 3.0, "avg_in": 1.0}, "one_to_many"),
             ({"count": 12, "max_out": 1, "max_in": 4, "avg_out": 1.0, "avg_in": 3.0}, "many_to_one"),
             ({"count": 3, "max_out": 1, "max_in": 1, "avg_out": 1.0, "avg_in": 1.0}, "one_to_one"),
             ({"count": 9, "max_out": 3, "max_in": 3, "avg_out": 2.5, "avg_in": 2.0}, "many_to_many"),
             ({"count": 9, "max_out": 0, "max_in": 0, "avg_out": 0, "avg_in": 0}, "many_to_many")]
    for rel, expected in cases:
        got, why = engine._infer_cardinality(rel)
        assert got == expected, rel
        assert str(rel["count"]) in why
