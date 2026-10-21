ALTER TABLE askdata.query_run DROP CONSTRAINT IF EXISTS query_run_datasource_id_fkey;
--;;
ALTER TABLE askdata.query_run ADD CONSTRAINT query_run_datasource_id_fkey
  FOREIGN KEY (datasource_id) REFERENCES askdata.datasource(id);
