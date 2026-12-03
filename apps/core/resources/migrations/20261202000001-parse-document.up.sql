CREATE TABLE askdata.parse_document (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id bigint NOT NULL REFERENCES askdata.tenant(id),
    owner_id bigint NOT NULL REFERENCES askdata.app_user(id) ON DELETE CASCADE,
    file_name text NOT NULL,
    checksum text NOT NULL,
    content bytea NOT NULL,
    excerpt text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, owner_id, checksum, file_name)
);
--;;
CREATE TABLE askdata.parse_document_output (
    document_id bigint NOT NULL REFERENCES askdata.parse_document(id) ON DELETE CASCADE,
    datasource_id bigint NOT NULL REFERENCES askdata.datasource(id) ON DELETE CASCADE,
    schema_name text NOT NULL,
    table_name text NOT NULL,
    parse_mode text NOT NULL,
    inserted_rows bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
--;;
CREATE INDEX parse_document_output_doc ON askdata.parse_document_output(document_id);
