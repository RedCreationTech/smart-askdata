DROP INDEX IF EXISTS askdata.logical_view_tenant_idx;
--;;
DROP TABLE IF EXISTS askdata.logical_view;
--;;
ALTER TABLE askdata.datasource DROP CONSTRAINT IF EXISTS datasource_type_check;
--;;
ALTER TABLE askdata.datasource ADD CONSTRAINT datasource_type_check
  CHECK (type IN ('postgresql','mysql','oracle','sqlserver','clickhouse','duckdb_file'));
