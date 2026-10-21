-- 允许删除数据源 (05 §2.4): 问数记录保留, 只把 datasource_id 置空 (SQL 文本与计划仍可追溯)。
ALTER TABLE askdata.query_run DROP CONSTRAINT IF EXISTS query_run_datasource_id_fkey;
--;;
ALTER TABLE askdata.query_run ADD CONSTRAINT query_run_datasource_id_fkey
  FOREIGN KEY (datasource_id) REFERENCES askdata.datasource(id) ON DELETE SET NULL;
