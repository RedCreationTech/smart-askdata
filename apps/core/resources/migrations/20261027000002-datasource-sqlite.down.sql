ALTER TABLE askdata.datasource DROP CONSTRAINT IF EXISTS datasource_type_check;
--;;
ALTER TABLE askdata.datasource ADD CONSTRAINT datasource_type_check
  CHECK (type IN ('postgresql','mysql','dameng','kingbase','neo4j','oracle','sqlserver','clickhouse','duckdb_file'));
