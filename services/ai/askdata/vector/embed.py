"""文本向量 (embedding)。默认本地运行 BAAI/bge-small-zh-v1.5 (fastembed + ONNX Runtime, 约 90 MB, 无需 GPU),
数据不出企业; 模型文件首次使用时下载到缓存目录, 离线部署时预先放入该目录即可。

环境变量:
  ASKDATA_EMBED=off                关闭向量召回
  ASKDATA_EMBED_MODEL              默认 BAAI/bge-small-zh-v1.5
  ASKDATA_EMBED_CACHE              模型缓存目录, 默认 ~/.cache/askdata/fastembed
"""
from __future__ import annotations

import functools
import logging
import os
from typing import Optional, Protocol, Sequence

import numpy as np

log = logging.getLogger("askdata.vector")

DEFAULT_MODEL = "BAAI/bge-small-zh-v1.5"


class Embedder(Protocol):
    model_name: str
    dim: int

    def encode(self, texts: Sequence[str]) -> np.ndarray: ...


def _normalize(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float32)
    n = np.linalg.norm(m, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return m / n


class FastEmbedder:
    """fastembed (ONNX) 封装; 输出 L2 归一化向量, 点积即余弦相似度。"""

    def __init__(self, model_name: str = DEFAULT_MODEL, cache_dir: Optional[str] = None):
        from fastembed import TextEmbedding

        self.model_name = model_name
        self._m = TextEmbedding(model_name, cache_dir=cache_dir)
        self.dim = int(self.encode(["维度探测"]).shape[1])

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, getattr(self, "dim", 0)), dtype=np.float32)
        return _normalize(np.array(list(self._m.embed(list(texts), batch_size=64))))


@functools.lru_cache(maxsize=1)
def from_env() -> Optional[Embedder]:
    """按环境变量加载; 模型不可用时返回 None, 规划器退回纯词典链接。"""
    if os.environ.get("ASKDATA_EMBED", "on").lower() in ("off", "0", "false", "no"):
        return None
    name = os.environ.get("ASKDATA_EMBED_MODEL", DEFAULT_MODEL)
    cache = os.environ.get("ASKDATA_EMBED_CACHE", os.path.expanduser("~/.cache/askdata/fastembed"))
    try:
        e = FastEmbedder(name, cache)
        log.info("向量模型已加载: %s (dim=%d)", name, e.dim)
        return e
    except Exception as ex:  # noqa: BLE001  向量召回是增强能力, 不可用时不影响主链路
        log.warning("向量模型不可用, 已关闭向量召回: %s", ex)
        return None
