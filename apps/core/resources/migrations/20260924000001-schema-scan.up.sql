-- 扫描改为后台任务 (06 §3.7): 每次扫描一条记录, 带摘要、与上次扫描相比的表结构变化和受影响的语义对象。
CREATE TABLE IF NOT EXISTS askdata.schema_scan (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  datasource_id bigint NOT NULL REFERENCES askdata.datasource(id) ON DELETE CASCADE,
  status        text NOT NULL CHECK (status IN ('running','succeeded','failed')),
  started_by    bigint REFERENCES askdata.app_user(id),
  started_at    timestamptz NOT NULL DEFAULT now(),
  finished_at   timestamptz,
  summary       jsonb,            -- {tables, columns, duration_ms, profile_errors}
  changes       jsonb,            -- {tables_added, tables_removed, columns_added, columns_removed, columns_changed}; 首次扫描为空
  impacts       jsonb,            -- [{kind, ref, label, reason}] 受影响的语义对象
  error         text
);
--;;
CREATE INDEX IF NOT EXISTS schema_scan_ds_idx ON askdata.schema_scan (datasource_id, id DESC);
--;;
-- 同一数据源同时只能有一个扫描在跑
CREATE UNIQUE INDEX IF NOT EXISTS schema_scan_running_uq ON askdata.schema_scan (datasource_id) WHERE status = 'running';
