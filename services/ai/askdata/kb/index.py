"""知识库检索: 片段来自元数据库 (Core 写入 kb_chunk), AI Plane 按文档加载到内存, 混合打分:

    score = 0.6 × 向量余弦 (bge-small-zh) + 0.4 × 关键词加权覆盖率

- 向量按 (模型, 文本哈希) 缓存在 vec_embedding (元数据库装了 pgvector 时), 重启或重新解析时只算新增的文本;
- 没有向量模型时只用关键词覆盖率, 相关性阈值相应调整;
- 只在 Core 传来的 doc_ids 范围内检索: 哪些文档对当前用户可见由 Core 决定 (ADR-007 / ADR-019)。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

from askdata.kb import text as kt
from askdata.vector.embed import Embedder
from askdata.vector.index import DDL as VEC_DDL, _hash, _vec_literal, pgvector_available

log = logging.getLogger("askdata.kb")

W_VEC, W_KW = 0.6, 0.4
# 相关性阈值 (用 Demo 资料与问题集校准, 见 tests/test_kb_index.py)
RELEVANT = 0.50          # 混合分: 可以作为回答依据
RELEVANT_VEC = 0.68      # 或者向量已经很像 (换了说法: “住酒店每晚能报多少” ≈ “住宿费每晚不超过…”)
STRONG = 0.65            # 混合分: 没有大模型时直接摘录原文作答
RELEVANT_KW = 0.5        # 只有关键词时
STRONG_KW = 0.7
MIN_KW = 0.15            # 关键词一个都没对上的片段, 向量再像也不算相关 (避免 “看起来像” 的误召回)


@dataclass
class _Doc:
    id: int
    title: str
    chunks: list[dict]
    tokens: list[frozenset]
    vecs: Optional[np.ndarray]


class EmbeddingCache:
    """文本向量: 有 pgvector 时读写 vec_embedding 缓存, 否则每次计算。"""

    def __init__(self, dsn: Optional[str], embedder: Optional[Embedder]):
        self.dsn, self.embedder = dsn, embedder
        self._pg: Optional[bool] = None

    def _use_pg(self) -> bool:
        if self._pg is None:
            self._pg = bool(self.dsn) and pgvector_available(self.dsn)
        return self._pg

    def encode(self, texts: list[str]) -> tuple[np.ndarray, int]:
        """→ (向量矩阵, 新计算的条数)。"""
        if self.embedder is None or not texts:
            return np.zeros((len(texts), 1), dtype=np.float32), 0
        if not self._use_pg():
            return self.embedder.encode(texts), len(texts)
        import psycopg2

        model = self.embedder.model_name
        hashes = [_hash(model, t) for t in texts]
        found: dict[str, np.ndarray] = {}
        try:
            with psycopg2.connect(self.dsn) as conn, conn.cursor() as cur:
                cur.execute(VEC_DDL)
                cur.execute("SELECT text_hash, embedding::text FROM askdata.vec_embedding WHERE model = %s AND text_hash = ANY(%s)",
                            (model, list(set(hashes))))
                for h, v in cur.fetchall():
                    found[h] = np.array(json.loads(v), dtype=np.float32)
                missing = [i for i, h in enumerate(hashes) if h not in found]
                if missing:
                    uniq = list(dict.fromkeys(texts[i] for i in missing))
                    vecs = self.embedder.encode(uniq)
                    by_text = dict(zip(uniq, vecs))
                    cur.executemany(
                        "INSERT INTO askdata.vec_embedding (model, text_hash, text, embedding) VALUES (%s, %s, %s, %s::vector)"
                        " ON CONFLICT DO NOTHING",
                        [(model, _hash(model, t), t, _vec_literal(v)) for t, v in by_text.items()])
                    for i in missing:
                        found[hashes[i]] = by_text[texts[i]]
        except Exception as e:  # noqa: BLE001  缓存失败时直接计算
            log.warning("向量缓存不可用, 直接计算: %s", e)
            self._pg = False
            return self.embedder.encode(texts), len(texts)
        return np.stack([found[h] for h in hashes]), len(missing)


def embed_text(title: str, chunk: dict) -> str:
    loc = (chunk.get("metadata") or {}).get("location") or ""
    return f"{title}\n{loc}\n{chunk['content']}"[:1200]


class KbIndex:
    def __init__(self, dsn: Optional[str], embedder: Optional[Embedder], loader: Optional[Callable[[list[int]], list[tuple]]] = None):
        """loader(doc_ids) → [(doc_id, title, chunk_id, ordinal, content, metadata)]; 默认从元数据库读取。"""
        self.dsn = dsn
        self.embedder = embedder
        self.cache = EmbeddingCache(dsn, embedder)
        self._loader = loader or self._db_rows
        self._docs: dict[int, _Doc] = {}
        self._lock = threading.RLock()

    # ---- 加载
    def _db_rows(self, doc_ids: list[int]) -> list[tuple]:
        if not self.dsn:
            raise RuntimeError("未配置 ASKDATA_META_DSN, 知识库不可用")
        import psycopg2

        with psycopg2.connect(self.dsn) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT d.id, d.title, c.id, c.ordinal, c.content, c.metadata FROM askdata.kb_document d"
                " JOIN askdata.kb_chunk c ON c.document_id = d.id WHERE d.id = ANY(%s) ORDER BY d.id, c.ordinal",
                (list(doc_ids),))
            return cur.fetchall()

    def load(self, doc_ids: list[int]) -> dict:
        """(重新) 加载这些文档的片段并计算向量。→ {documents, chunks, embedded, ms}"""
        t0 = time.monotonic()
        rows = self._loader(list(doc_ids))
        grouped: dict[int, _Doc] = {}
        for doc_id, title, chunk_id, ordinal, content, meta in rows:
            meta = meta if isinstance(meta, dict) else json.loads(meta or "{}")
            d = grouped.setdefault(doc_id, _Doc(doc_id, title, [], [], None))
            d.chunks.append({"chunk_id": chunk_id, "ordinal": ordinal, "content": content, "metadata": meta})
        embedded = 0
        for d in grouped.values():
            d.tokens = [kt.doc_tokens(f"{(c['metadata'] or {}).get('location', '')}\n{c['content']}") for c in d.chunks]
            if self.embedder is not None:
                d.vecs, n = self.cache.encode([embed_text(d.title, c) for c in d.chunks])
                embedded += n
        with self._lock:
            for i in doc_ids:
                self._docs.pop(i, None)
            self._docs.update(grouped)
        return {"documents": len(grouped), "chunks": sum(len(d.chunks) for d in grouped.values()),
                "embedded": embedded, "ms": int((time.monotonic() - t0) * 1000)}

    def drop(self, doc_ids: list[int]) -> None:
        with self._lock:
            for i in doc_ids:
                self._docs.pop(i, None)

    def ensure(self, doc_ids: list[int]) -> None:
        with self._lock:
            missing = [i for i in doc_ids if i not in self._docs]
        if missing:
            self.load(missing)

    def loaded(self) -> list[int]:
        with self._lock:
            return sorted(self._docs)

    # ---- 检索
    def search(self, query: str, doc_ids: list[int], k: int = 6) -> dict:
        """→ {hits: [{chunk_id, document_id, title, ordinal, content, location, metadata, score, vector, keyword,
        matched, relevant, strong}], kind, tokens, mode}"""
        kind = kt.question_kind(query)
        q = kt.query_tokens(query)
        mode = "hybrid" if self.embedder is not None else "keyword"
        if not doc_ids or not q:
            return {"hits": [], "kind": kind, "tokens": q, "mode": mode}
        self.ensure(doc_ids)
        with self._lock:
            docs = [self._docs[i] for i in doc_ids if i in self._docs]
        cands = [(d, j) for d in docs for j in range(len(d.chunks))]
        if not cands:
            return {"hits": [], "kind": kind, "tokens": q, "mode": mode}
        weights = kt.idf(q, [d.tokens[j] for d, j in cands])
        qv = self.embedder.encode([query])[0] if self.embedder is not None else None
        scored = []
        for d, j in cands:
            kw, matched = kt.coverage(q, d.tokens[j], weights)
            if qv is not None and d.vecs is not None and d.vecs.shape[1] == qv.shape[0]:
                vec = float(d.vecs[j] @ qv)
                score = W_VEC * vec + W_KW * kw
                relevant = (score >= RELEVANT or vec >= RELEVANT_VEC) and kw >= MIN_KW
                strong = score >= STRONG and kw >= MIN_KW
            else:
                vec = None
                score = kw
                relevant, strong = kw >= RELEVANT_KW, kw >= STRONG_KW
            scored.append((score, d, j, vec, kw, matched, relevant, strong))
        scored.sort(key=lambda x: -x[0])
        hits = []
        for score, d, j, vec, kw, matched, relevant, strong in scored[:k]:
            c = d.chunks[j]
            hits.append({"chunk_id": c["chunk_id"], "document_id": d.id, "title": d.title, "ordinal": c["ordinal"],
                         "content": c["content"], "location": (c["metadata"] or {}).get("location") or "",
                         "metadata": c["metadata"], "score": round(score, 4),
                         "vector": None if vec is None else round(vec, 4), "keyword": round(kw, 4),
                         "matched": matched, "relevant": relevant, "strong": strong})
        return {"hits": hits, "kind": kind, "tokens": q, "mode": mode}
