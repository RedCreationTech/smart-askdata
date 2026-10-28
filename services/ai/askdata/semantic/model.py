"""语义模型 (Release 快照) 的内存表示与图查询。结构见 docs/design/01-semantic-layer.md。"""
from __future__ import annotations

import hashlib
import json
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Optional


@dataclass(frozen=True)
class Edge:
    src: str          # ds ref (many 侧)
    dst: str          # ds ref (one 侧)
    on: tuple[tuple[str, str], ...]


class SemanticError(Exception):
    def __init__(self, code: str, message: str, **details: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


class SemanticModel:
    def __init__(self, snapshot: dict, release_id: int = 1):
        self.release_id = release_id
        self.snapshot = snapshot
        self.snapshot_hash = "sha256:" + hashlib.sha256(
            json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        self.datasources = {d["code"]: d for d in snapshot.get("datasources", [])}
        self.datasets = {d["ref"]: d for d in snapshot["datasets"]}
        self.dimensions = {d["ref"]: d for d in snapshot["dimensions"]}
        self.metrics = {m["ref"]: m for m in snapshot["metrics"]}
        self.terms = snapshot.get("terms", [])
        self.security = snapshot.get("security", {})
        self.edges: dict[str, list[Edge]] = {}
        for r in snapshot.get("relationships", []):
            if r.get("cardinality", "many_to_one") not in ("many_to_one", "one_to_one"):
                continue
            e = Edge(r["from"], r["to"], tuple(tuple(p) for p in r["on"]))
            self.edges.setdefault(e.src, []).append(e)
        self._check_refs()

    # ------------------------------------------------------------------ 基础
    def _check_refs(self) -> None:
        for d in self.dimensions.values():
            if d["dataset"] not in self.datasets:
                raise SemanticError("model.unknown_ref", f"{d['ref']} 引用了不存在的数据集 {d['dataset']}")
        for m in self.metrics.values():
            for k in ("numerator", "denominator"):
                if k in m and m[k] not in self.metrics:
                    raise SemanticError("model.unknown_ref", f"{m['ref']}.{k} 不存在")

    def has_ref(self, ref: str) -> bool:
        return ref in self.metrics or ref in self.dimensions or ref in self.datasets

    def label(self, ref: str) -> str:
        obj = self.metrics.get(ref) or self.dimensions.get(ref) or self.datasets.get(ref)
        return obj["label"] if obj else ref

    def datasource_of_dataset(self, ds: str) -> str:
        return self.datasets[ds]["datasource"]

    def dialect_of(self, datasource_code: str) -> str:
        """问数 SQL 的生成方言。达梦读语句已在真库上跑通 (走 Core 的 JDBC 通道), 用 postgres 方言。"""
        t = self.datasources.get(datasource_code, {}).get("type", "postgresql")
        dialect = {"postgresql": "postgres", "mysql": "mysql", "dameng": "postgres"}.get(t)
        if dialect is None:
            raise SemanticError("model.unsupported_dialect",
                                f"数据源类型 {t} 暂不支持问数查询 (金仓待方言验证后再放开)")
        return dialect

    # ------------------------------------------------------------------ 图
    def path(self, src: str, dst: str) -> Optional[list[Edge]]:
        """沿 many_to_one 方向的最短 JOIN 路径; src == dst 返回 []。不可达返回 None。"""
        return _bfs(self, src, dst)

    def reachable(self, src: str) -> set[str]:
        seen, q = {src}, deque([src])
        while q:
            cur = q.popleft()
            for e in self.edges.get(cur, []):
                if e.dst not in seen:
                    seen.add(e.dst)
                    q.append(e.dst)
        return seen

    # ------------------------------------------------------------------ 指标
    def atomic_metrics(self, ref: str, _stack: tuple = ()) -> list[str]:
        """把 ratio/derived 展开为 simple 指标 (去重, 保持顺序)。"""
        if ref in _stack:
            raise SemanticError("model.cycle", f"指标循环引用: {' -> '.join(_stack + (ref,))}")
        m = self.metrics.get(ref)
        if m is None:
            raise SemanticError("plan.unknown_ref", f"未知指标 {ref}", ref=ref)
        if m["type"] == "simple":
            return [ref]
        out: list[str] = []
        if m["type"] == "ratio":
            parts = [m["numerator"], m["denominator"]]
        elif m["type"] == "derived":
            parts = derived_refs(m["expr"])
        else:
            raise SemanticError("model.metric_type", f"不支持的指标类型 {m['type']}")
        for p in parts:
            for a in self.atomic_metrics(p, _stack + (ref,)):
                if a not in out:
                    out.append(a)
        return out

    def metric_dataset(self, simple_ref: str) -> str:
        return self.metrics[simple_ref]["measure"]["dataset"]

    def metric_time_dimension(self, simple_ref: str) -> Optional[str]:
        m = self.metrics[simple_ref]
        return m.get("time_dimension") or self.datasets[m["measure"]["dataset"]].get("default_time_dimension")

    def allowed_dimensions(self, metric_ref: str) -> Optional[set[str]]:
        a = self.metrics[metric_ref].get("allowed_dimensions", "reachable")
        return None if a == "reachable" else set(a)

    def dimension_allowed(self, metric_ref: str, dim_ref: str) -> bool:
        """维度对指标可用: 在白名单内 (如有) 且对其展开后的每个原子指标可达。"""
        allowed = self.allowed_dimensions(metric_ref)
        if allowed is not None and dim_ref not in allowed:
            return False
        dim_ds = self.dimensions[dim_ref]["dataset"]
        for a in self.atomic_metrics(metric_ref):
            a_allowed = self.allowed_dimensions(a)
            if a_allowed is not None and dim_ref not in a_allowed and not self._is_time_dim_of(a, dim_ref):
                return False
            if self.path(self.metric_dataset(a), dim_ds) is None:
                return False
        return True

    def _is_time_dim_of(self, simple_ref: str, dim_ref: str) -> bool:
        return self.metric_time_dimension(simple_ref) == dim_ref


def derived_refs(expr: str) -> list[str]:
    import re
    return re.findall(r"\{(metric\.[a-z0-9_]+)\}", expr)


def _bfs(model: SemanticModel, src: str, dst: str) -> Optional[list[Edge]]:
    if src == dst:
        return []
    prev: dict[str, Edge] = {}
    q = deque([src])
    seen = {src}
    while q:
        cur = q.popleft()
        for e in model.edges.get(cur, []):
            if e.dst in seen:
                continue
            seen.add(e.dst)
            prev[e.dst] = e
            if e.dst == dst:
                path = [e]
                while path[0].src != src:
                    path.insert(0, prev[path[0].src])
                return path
            q.append(e.dst)
    return None


@lru_cache(maxsize=32)
def load_file(path: str, release_id: int = 1) -> SemanticModel:
    with open(path, encoding="utf-8") as f:
        return SemanticModel(json.load(f), release_id)
