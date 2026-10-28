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


class Result(list):
    def keys(self):
        return ["n"]


class Session:
    def __init__(self, nodes, edges):
        self.nodes, self.edges = nodes, edges

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def run(self, query, **_params):
        if "RETURN n LIMIT" in query:
            return [{"n": n} for n in self.nodes]
        if "RETURN r" in query:
            return [{"r": r} for r in self.edges]
        raise AssertionError(query)


class Driver:
    def __init__(self, nodes, edges):
        self._session = Session(nodes, edges)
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
