ALTER TABLE askdata.data_pipeline ADD COLUMN input_refs jsonb;
--;;
CREATE TABLE askdata.data_api_release (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    api_id bigint NOT NULL REFERENCES askdata.data_api(id) ON DELETE CASCADE,
    version integer NOT NULL,
    pipeline_revision integer,
    slug text NOT NULL,
    name text NOT NULL,
    method text NOT NULL,
    graph jsonb NOT NULL,
    sql_text text NOT NULL,
    sources text[] NOT NULL,
    input_refs jsonb,
    published_by bigint REFERENCES askdata.app_user(id),
    published_at timestamptz NOT NULL,
    UNIQUE (api_id, version)
);
--;;
INSERT INTO askdata.data_api_release
(api_id, version, slug, name, method, graph, sql_text, sources, published_by, published_at)
SELECT id, version, slug, name, method, graph, sql_text, sources, published_by, published_at FROM askdata.data_api;
