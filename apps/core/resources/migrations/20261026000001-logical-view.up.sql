-- 智治引擎 M4 (指标4): 跨源逻辑视图 — 视图 SQL 由 Core 保存与鉴权, AI Plane 用 DuckDB 联邦执行。
-- 同时补齐 M1 引入的数据源类型 (基线 CHECK 约束尚未包含达梦/金仓/Neo4j)。
ALTER TABLE askdata.datasource DROP CONSTRAINT IF EXISTS datasource_type_check;
--;;
ALTER TABLE askdata.datasource ADD CONSTRAINT datasource_type_check
  CHECK (type IN ('postgresql','mysql','dameng','kingbase','neo4j','oracle','sqlserver','clickhouse','duckdb_file'));
--;;
CREATE TABLE IF NOT EXISTS askdata.logical_view (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id   bigint NOT NULL REFERENCES askdata.tenant(id),
  code        text NOT NULL,
  name        text NOT NULL,
  description text,
  sql_text    text NOT NULL,
  sources     text[] NOT NULL DEFAULT '{}',          -- SQL 实际引用的数据源编码 (保存时由 AI Plane 校验得出)
  params      text[] NOT NULL DEFAULT '{}',          -- 命名参数 $name, 查询时由调用方绑定
  max_rows    int NOT NULL DEFAULT 1000,
  timeout_ms  int NOT NULL DEFAULT 30000,
  status      text NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
  revision    int NOT NULL DEFAULT 1,
  created_by  bigint REFERENCES askdata.app_user(id),
  updated_by  bigint REFERENCES askdata.app_user(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, code)
);
--;;
CREATE INDEX IF NOT EXISTS logical_view_tenant_idx ON askdata.logical_view (tenant_id, id DESC);
