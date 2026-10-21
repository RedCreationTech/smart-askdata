"""向量索引: 语义对象 (指标/维度名称与同义词) 和维度值的文本向量。

两种后端, 接口相同:
  - PgVectorIndex: 向量存在元数据库 (pgvector), 相似度检索在数据库里做 (ORDER BY embedding <=> q);
                   同一文本的向量按 (模型, 文本哈希) 缓存, 发布新版本时只需计算新增文本。
  - MemoryIndex:   没有 pgvector 时的退路, 向量放内存, numpy 点积。
选择: ASKDATA_VECTOR_STORE=auto|pgvector|memory (默认 auto: 元数据库装了 pgvector 就用它)。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

import numpy as np

from askdata.semantic.model import SemanticModel
from askdata.vector.embed import Embedder

log = logging.getLogger("askdata.vector")


@dataclass(frozen=True)
class Doc:
    kind: str                 # metric | dimension | value
    ref: str                  # 指标/维度 ref; value 时为所属维度
    text: str                 # 被向量化的文字
    source: str = "label"     # label | synonym | value | value_label | value_alias
    values: tuple = ()        # value 时的存储值


@dataclass(frozen=True)
class Hit:
    kind: str
    ref: str
    text: str
    score: float
    source: str = "label"
    values: tuple = ()


def docs_for(model: SemanticModel, value_index: Optional[dict[str, list[str]]] = None) -> list[Doc]:
    """从 Release 生成待索引的文档。指标只用名称与同义词 (口径说明太长, 会把相似度拉平)。"""
    docs: list[Doc] = []
    for ref, m in model.metrics.items():
        docs.append(Doc("metric", ref, m["label"]))
    for ref, d in model.dimensions.items():
        docs.append(Doc("dimension", ref, d["label"]))
        for raw, label in (d.get("value_labels") or {}).items():
            if raw not in ("true", "false"):
                docs.append(Doc("value", ref, label, "value_label", (raw,)))
    for t in model.terms:
        tg = t["target"]
        if t["kind"] == "synonym" and isinstance(tg, str):
            kind = {"metric": "metric", "dim": "dimension"}.get(tg.split(".")[0])
            if kind:
                docs.append(Doc(kind, tg, t["text"], "synonym"))
        elif t["kind"] == "value_alias":
            docs.append(Doc("value", tg["dim"], t["text"], "value_alias", tuple(tg.get("values") or [tg.get("value")])))
    for dim, values in (value_index or {}).items():
        for v in values:
            if v is not None and str(v).strip():
                docs.append(Doc("value", dim, str(v), "value", (str(v),)))
    return list(dict.fromkeys(docs))


def _best(hits: Iterable[Hit], k: int) -> list[Hit]:
    """同一对象 (kind, ref, values) 只保留得分最高的一条。"""
    best: dict[tuple, Hit] = {}
    for h in hits:
        key = (h.kind, h.ref, h.values)
        if key not in best or h.score > best[key].score:
            best[key] = h
    return sorted(best.values(), key=lambda h: -h.score)[:k]


class MemoryIndex:
    backend = "memory"

    def __init__(self, docs: list[Doc], embedder: Embedder):
        self.docs = docs
        self.embedder = embedder
        self.vecs = embedder.encode([d.text for d in docs]) if docs else np.zeros((0, 1), dtype=np.float32)

    def search(self, text: str, kinds: Sequence[str] = ("metric",), k: int = 5, ref: Optional[str] = None) -> list[Hit]:
        if not self.docs or not text.strip():
            return []
        q = self.embedder.encode([text])[0]
        idx = [i for i, d in enumerate(self.docs) if d.kind in kinds and (ref is None or d.ref == ref)]
        if not idx:
            return []
        scores = self.vecs[idx] @ q
        order = np.argsort(-scores)[: k * 4]
        return _best((Hit(self.docs[idx[j]].kind, self.docs[idx[j]].ref, self.docs[idx[j]].text, float(scores[j]),
                          self.docs[idx[j]].source, self.docs[idx[j]].values) for j in order), k)


def _vec_literal(v: np.ndarray) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v.tolist()) + "]"


def _hash(model_name: str, text: str) -> str:
    return hashlib.sha256(f"{model_name}\x00{text}".encode()).hexdigest()


DDL = """
CREATE TABLE IF NOT EXISTS askdata.vec_embedding (
  model      text NOT NULL,
  text_hash  text NOT NULL,
  text       text NOT NULL,
  embedding  vector NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (model, text_hash)
);
CREATE TABLE IF NOT EXISTS askdata.vec_doc (
  release_id bigint NOT NULL,
  model      text NOT NULL,
  kind       text NOT NULL,
  ref        text NOT NULL,
  vals       jsonb NOT NULL DEFAULT '[]',
  text       text NOT NULL,
  source     text NOT NULL,
  text_hash  text NOT NULL
);
CREATE INDEX IF NOT EXISTS vec_doc_release_idx ON askdata.vec_doc (release_id, model, kind);
"""


def pgvector_available(dsn: str) -> bool:
    import psycopg2
    try:
        with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
            return cur.fetchone() is not None
    except Exception as e:  # noqa: BLE001
        log.warning("检查 pgvector 失败: %s", e)
        return False


class PgVectorIndex:
    backend = "pgvector"

    def __init__(self, dsn: str, release_id: int, docs: list[Doc], embedder: Embedder):
        import psycopg2

        self.dsn, self.release_id, self.embedder = dsn, release_id, embedder
        self.model_name = embedder.model_name
        self._lock = threading.Lock()
        self._conn = psycopg2.connect(dsn)
        self._conn.autocommit = False
        self._sync(docs)
        self._conn.autocommit = True

    def _sync(self, docs: list[Doc]) -> None:
        """写入本版本的文档; 只为缓存里没有的文本计算向量。"""
        with self._conn.cursor() as cur:
            cur.execute(DDL)
            cur.execute("SELECT pg_advisory_xact_lock(hashtext('askdata.vec:' || %s))", (str(self.release_id),))
            hashes = {d.text: _hash(self.model_name, d.text) for d in docs}
            cur.execute("SELECT text_hash FROM askdata.vec_embedding WHERE model = %s AND text_hash = ANY(%s)",
                        (self.model_name, list(set(hashes.values()))))
            have = {r[0] for r in cur.fetchall()}
            missing = sorted({t for t, h in hashes.items() if h not in have})
            if missing:
                vecs = self.embedder.encode(missing)
                cur.executemany(
                    "INSERT INTO askdata.vec_embedding (model, text_hash, text, embedding) VALUES (%s, %s, %s, %s::vector)"
                    " ON CONFLICT DO NOTHING",
                    [(self.model_name, hashes[t], t, _vec_literal(v)) for t, v in zip(missing, vecs)])
            cur.execute("DELETE FROM askdata.vec_doc WHERE release_id = %s AND model = %s", (self.release_id, self.model_name))
            cur.executemany(
                "INSERT INTO askdata.vec_doc (release_id, model, kind, ref, vals, text, source, text_hash)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                [(self.release_id, self.model_name, d.kind, d.ref, json.dumps(list(d.values), ensure_ascii=False),
                  d.text, d.source, hashes[d.text]) for d in docs])
        self._conn.commit()
        log.info("pgvector 索引已同步: release=%s 文档 %d, 新计算向量 %d", self.release_id, len(docs), len(missing))

    def search(self, text: str, kinds: Sequence[str] = ("metric",), k: int = 5, ref: Optional[str] = None) -> list[Hit]:
        if not text.strip():
            return []
        q = _vec_literal(self.embedder.encode([text])[0])
        sql = ("SELECT d.kind, d.ref, d.vals, d.text, d.source, 1 - (e.embedding <=> %s::vector) AS score"
               " FROM askdata.vec_doc d JOIN askdata.vec_embedding e ON e.model = d.model AND e.text_hash = d.text_hash"
               " WHERE d.release_id = %s AND d.model = %s AND d.kind = ANY(%s)"
               + (" AND d.ref = %s" if ref else "") +
               " ORDER BY e.embedding <=> %s::vector LIMIT %s")
        params = [q, self.release_id, self.model_name, list(kinds)] + ([ref] if ref else []) + [q, k * 4]
        with self._lock:
            try:
                with self._conn.cursor() as cur:
                    cur.execute(sql, params)
                    rows = cur.fetchall()
            except Exception:
                import psycopg2
                self._conn = psycopg2.connect(self.dsn)
                self._conn.autocommit = True
                with self._conn.cursor() as cur:
                    cur.execute(sql, params)
                    rows = cur.fetchall()
        return _best((Hit(kind, r, text_, float(score), source, tuple(vals if isinstance(vals, list) else json.loads(vals)))
                      for kind, r, vals, text_, source, score in rows), k)


def build_index(model: SemanticModel, value_index: Optional[dict[str, list[str]]], embedder: Optional[Embedder],
                dsn: Optional[str] = None, mode: Optional[str] = None):
    """按配置选择后端; 任何失败都退回内存索引, embedder 为空时返回 None (关闭向量召回)。"""
    if embedder is None:
        return None
    docs = docs_for(model, value_index)
    mode = (mode or os.environ.get("ASKDATA_VECTOR_STORE", "auto")).lower()
    if mode != "memory" and dsn and model.release_id and pgvector_available(dsn):
        try:
            return PgVectorIndex(dsn, model.release_id, docs, embedder)
        except Exception as e:  # noqa: BLE001
            log.warning("pgvector 索引失败, 退回内存索引: %s", e)
    elif mode == "pgvector":
        log.warning("要求使用 pgvector, 但元数据库未安装 vector 扩展; 退回内存索引")
    return MemoryIndex(docs, embedder)
