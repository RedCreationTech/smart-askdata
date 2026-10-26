"""跨源逻辑视图与联邦查询 (指标 4)。"""
from askdata.federation.engine import query, validate
from askdata.federation.sql import FederationError

__all__ = ["query", "validate", "FederationError"]
