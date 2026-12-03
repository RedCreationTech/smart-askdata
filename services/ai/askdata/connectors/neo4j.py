"""Neo4j 图数据库连接器: 官方 neo4j 驱动 + DB-API 兼容薄壳, 让既有的 cursor() 调用链原样工作。

元数据投影规则: 节点标签 → "表" (schema=graph, type=node_label), 列 = 采样到的属性键;
关系类型 → "表" (type=relationship), 列 = 属性键 + start/end 标签说明。
预览 = MATCH (n:`Label`) RETURN properties(n) LIMIT k。
"""
from __future__ import annotations

from typing import Any, Optional

from askdata.connectors.base import ConnectorSpec, json_value, profile_column

PROFILE_ROWS = 200
MAX_LABELS = 300


class _Cursor:
    def __init__(self, session):
        self._session = session
        self._rows: list = []
        self._keys: list[str] = []
        self.description: list = []

    def execute(self, cypher: str, params: Optional[dict] = None):
        result = self._session.run(cypher, params or {})
        self._keys = list(result.keys())
        self._rows = [list(r) for r in result]
        self.description = [(k, None, None, None, None, None, None) for k in self._keys]

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchmany(self, n: int):
        out, self._rows = self._rows[:n], self._rows[n:]
        return out

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Neo4jConn:
    """DB-API 风格包装: conn.cursor() 返回执行 Cypher 的游标。"""

    def __init__(self, driver, session):
        self._driver, self._session = driver, session

    def cursor(self):
        return _Cursor(self._session)

    def commit(self):
        pass                                  # auto-commit session, 保留 DB-API 接口一致性

    def rollback(self):
        pass

    def close(self):
        try:
            self._session.close()
        finally:
            self._driver.close()


def open(cfg: dict, timeout_ms: int, writable: bool = False) -> Neo4jConn:
    try:
        from neo4j import GraphDatabase
    except ImportError:
        from askdata.compiler.execute import ExecutionError
        raise ExecutionError("driver.missing", "Neo4j 驱动未安装: pip install neo4j") from None
    uri = cfg.get("uri") or f"bolt://{cfg.get('host', 'localhost')}:{int(cfg.get('port', 7687))}"
    driver = GraphDatabase.driver(uri, auth=(cfg.get("user", "neo4j"), cfg.get("password", "")),
                                  connection_timeout=10)
    try:
        driver.verify_connectivity()
        session = driver.session(database=cfg.get("database") or None)
    except Exception:
        driver.close()
        raise
    return Neo4jConn(driver, session)


def _py_type(v: Any) -> str:
    if isinstance(v, bool):
        return "Boolean"
    if isinstance(v, int):
        return "Integer"
    if isinstance(v, float):
        return "Float"
    if isinstance(v, list):
        return "List"
    if isinstance(v, dict):
        return "Map"
    return "String"


def _ident(name: str) -> str:
    """Cypher 反引号标识符转义。"""
    return "`" + name.replace("`", "``") + "`"


def probe(conn, cfg: dict):
    with conn.cursor() as cur:
        cur.execute("CALL dbms.components() YIELD name, versions, edition RETURN name, versions[0] AS v, edition")
        row = cur.fetchone() or ["neo4j", None, None]
        cur.execute("MATCH (n) RETURN count(n) AS c")
        n = (cur.fetchone() or [None])[0]
    return f"{row[0]} {row[1]} ({row[2]})", False, f"图数据库不做只读账号核验; 当前共 {n} 个节点"


def introspect(conn, cfg: dict, profile: bool = True) -> list[dict]:
    out: list[dict] = []
    with conn.cursor() as cur:
        cur.execute("CALL db.labels() YIELD label RETURN label")
        labels = [r[0] for r in cur.fetchall()][:MAX_LABELS]
        cur.execute("CALL db.relationshipTypes() YIELD relationshipType RETURN relationshipType")
        rel_types = [r[0] for r in cur.fetchall()][:MAX_LABELS]
        unique = set()
        try:
            cur.execute("SHOW CONSTRAINTS YIELD entityType, labelsOrTypes, properties, constraintType"
                        " RETURN entityType, labelsOrTypes, properties, constraintType")
            for etype, lts, props, ctype in cur.fetchall():
                if ctype in ("UNIQUENESS", "NODE_KEY") and lts and props:
                    unique.add((lts[0], props[0]))
        except Exception:  # noqa: BLE001  版本差异 (SHOW CONSTRAINTS 字段不同) 不影响主流程
            pass
        for label in labels:
            tb = {"schema": "graph", "name": label, "type": "node_label",
                  "comment": "节点标签投影: node_id = Neo4j elementId, labels = 该节点的全部标签",
                  "row_estimate": None, "columns": []}
            try:
                cur.execute(f"MATCH (n:{_ident(label)}) RETURN count(n) AS c")
                tb["row_estimate"] = (cur.fetchone() or [None])[0]
                tb["columns"] = [
                    {"name": "node_id", "ordinal": 1, "data_type": "String", "nullable": False,
                     "comment": "Neo4j elementId", "is_pk": True, "fk_ref": None},
                    {"name": "labels", "ordinal": 2, "data_type": "List", "nullable": True,
                     "comment": "节点全部标签", "is_pk": False, "fk_ref": None}]
                samples: dict[str, list] = {}
                if profile and tb["row_estimate"]:
                    cur.execute(f"MATCH (n:{_ident(label)}) RETURN properties(n) AS p LIMIT {PROFILE_ROWS}")
                    for (props,) in cur.fetchall():
                        for k, v in (props or {}).items():
                            samples.setdefault(k, []).append(v)
                elif tb["row_estimate"]:
                    cur.execute(f"MATCH (n:{_ident(label)}) UNWIND keys(n) AS k RETURN DISTINCT k LIMIT 200")
                    for (k,) in cur.fetchall():
                        samples.setdefault(k, [])
                taken = {c["name"] for c in tb["columns"]}
                for k in sorted(samples):
                    if k in taken:
                        continue                        # 同名属性让位于投影自带的标识列
                    vals = samples[k]
                    col = {"name": k, "ordinal": len(tb["columns"]) + 1,
                           "data_type": next((_py_type(v) for v in vals if v is not None), "String"),
                           "nullable": True, "comment": None,
                           "is_pk": (label, k) in unique, "fk_ref": None}
                    if vals:
                        col["profile"] = profile_column(vals)
                    tb["columns"].append(col)
            except Exception as e:  # noqa: BLE001
                tb["profile_error"] = (str(e).strip().splitlines() or [type(e).__name__])[0][:300]
            out.append(tb)
        for rt in rel_types:
            tb = {"schema": "graph", "name": f"edge_{rt}", "type": "relationship",
                  "row_estimate": None, "columns": [
                      {"name": "rel_id", "ordinal": 1, "data_type": "String", "nullable": False,
                       "comment": "关系 elementId", "is_pk": True, "fk_ref": None},
                      {"name": "start_id", "ordinal": 2, "data_type": "String", "nullable": False,
                       "comment": "起点节点 elementId", "is_pk": False, "fk_ref": None},
                      {"name": "end_id", "ordinal": 3, "data_type": "String", "nullable": False,
                       "comment": "终点节点 elementId", "is_pk": False, "fk_ref": None},
                      {"name": "start_label", "ordinal": 4, "data_type": "String", "nullable": True,
                       "comment": "起点节点标签", "is_pk": False, "fk_ref": None},
                      {"name": "end_label", "ordinal": 5, "data_type": "String", "nullable": True,
                       "comment": "终点节点标签", "is_pk": False, "fk_ref": None}]}
            try:
                cur.execute(f"MATCH ()-[r:{_ident(rt)}]->() RETURN count(r) AS c")
                tb["row_estimate"] = (cur.fetchone() or [None])[0]
                ends = ""
                try:
                    cur.execute(f"MATCH (a)-[r:{_ident(rt)}]->(b) RETURN DISTINCT labels(a)[0], labels(b)[0] LIMIT 20")
                    pairs = cur.fetchall()
                    if pairs:
                        ends = ", ".join(sorted({f"{p[0] or '?'}->{p[1] or '?'}" for p in pairs}))
                except Exception:  # noqa: BLE001
                    pass
                tb["comment"] = (f"关系类型 :{rt} 的邻接表; 关系端点: {ends}" if ends
                                 else f"关系类型 :{rt} 的邻接表")
                samples = {}
                if tb["row_estimate"]:
                    cur.execute(f"MATCH ()-[r:{_ident(rt)}]->() RETURN properties(r) AS p LIMIT {PROFILE_ROWS}")
                    for (props,) in cur.fetchall():
                        for k, v in (props or {}).items():
                            samples.setdefault(k, []).append(v)
                taken = {c["name"] for c in tb["columns"]}
                for k in sorted(samples):
                    if k in taken:
                        continue                        # 同名属性让位于标识列
                    col = {"name": k, "ordinal": len(tb["columns"]) + 1,
                           "data_type": next((_py_type(v) for v in samples[k] if v is not None), "String"),
                           "nullable": True, "comment": None, "is_pk": False, "fk_ref": None}
                    col["profile"] = profile_column(samples[k])
                    tb["columns"].append(col)
            except Exception as e:  # noqa: BLE001
                tb["profile_error"] = (str(e).strip().splitlines() or [type(e).__name__])[0][:300]
            out.append(tb)
    return out


def sample(conn, cfg: dict, schema: Optional[str], table: str, limit: int,
           offset: int = 0, order_by: Optional[list[str]] = None) -> dict:
    limit = max(1, min(int(limit), 100))
    offset = max(0, min(int(offset), 1_000_000))
    if table.startswith("edge_") or table.startswith(":"):
        rt = table[len("edge_"):] if table.startswith("edge_") else table[1:]
        head = ["rel_id", "start_id", "end_id", "start_label", "end_label"]
        cypher = (f"MATCH (a)-[r:{_ident(rt)}]->(b) RETURN elementId(r), elementId(a), elementId(b), "
                  f"labels(a)[0], labels(b)[0], properties(r) AS p ORDER BY elementId(r) SKIP {offset} LIMIT {limit + 1}")
    else:
        head = ["node_id", "labels"]
        cypher = (f"MATCH (n:{_ident(table)}) RETURN elementId(n), labels(n), properties(n) AS p "
                  f"ORDER BY elementId(n) SKIP {offset} LIMIT {limit + 1}")
    with conn.cursor() as cur:
        cur.execute(cypher)
        all_recs = [list(r) for r in cur.fetchall()]
        recs = all_recs[:limit]
    names: list[str] = list(head)
    for r in recs:
        for k in (r[-1] or {}):
            if k not in names:
                names.append(k)
    rows = [[json_value(v) for v in r[:-1]] + [json_value((r[-1] or {}).get(k)) for k in names[len(head):]]
            for r in recs]
    return {"columns": names, "rows": rows, "sql": cypher, "offset": offset, "limit": limit,
            "sort_keys": [head[0]], "pageable": True, "has_more": len(all_recs) > limit}


spec = ConnectorSpec(type="neo4j", label="Neo4j 图数据库", default_port=7687,
                     kind="graph", dialect=None, queryable=False,
                     opener=open, probe=probe, introspector=introspect, sampler=sample)
