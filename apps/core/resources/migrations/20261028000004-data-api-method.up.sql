ALTER TABLE askdata.data_api ADD COLUMN IF NOT EXISTS method text NOT NULL DEFAULT 'both';
--;;
ALTER TABLE askdata.data_api ADD CONSTRAINT data_api_method_check CHECK (method IN ('get', 'post', 'both'));
