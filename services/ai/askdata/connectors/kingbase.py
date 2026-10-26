"""金仓 KingbaseES 连接器: V8 默认兼容 PostgreSQL 网络协议, 直接复用 psycopg2 与 PG 元数据查询。

与 PostgreSQL 的差异只在默认端口 (54321) 与版本串 (含 KingbaseES)。若实例运行在 Oracle 兼容模式下
pg_catalog 仍可用, 元数据采集不受影响; statement_timeout / default_transaction_read_only 均被支持。
"""
from __future__ import annotations

from askdata.connectors import postgresql as pg
from askdata.connectors.base import ConnectorSpec, make_sql_sampler


def probe(conn, cfg: dict):
    version, readonly, detail = pg.probe(conn, cfg)
    return version, readonly, detail


spec = ConnectorSpec(type="kingbase", label="金仓 KingbaseES", default_port=54321,
                     dialect="postgres", queryable=False,   # 问数链路待 M2 方言验证后再放开
                     opener=pg.open, probe=probe, introspector=pg.introspect,
                     sampler=make_sql_sampler("postgres", schema_prefix=True))
