UPDATE askdata.role SET permissions = array_remove(permissions, 'kb.manage');
--;;
ALTER TABLE askdata.query_run DROP COLUMN IF EXISTS doc_answer;
--;;
DROP INDEX IF EXISTS askdata.kb_document_checksum_idx;
--;;
DROP INDEX IF EXISTS askdata.kb_document_tenant_idx;
--;;
ALTER TABLE askdata.kb_document
  DROP COLUMN IF EXISTS file_name, DROP COLUMN IF EXISTS size_bytes, DROP COLUMN IF EXISTS content,
  DROP COLUMN IF EXISTS roles, DROP COLUMN IF EXISTS tags, DROP COLUMN IF EXISTS chunk_count,
  DROP COLUMN IF EXISTS char_count, DROP COLUMN IF EXISTS page_count, DROP COLUMN IF EXISTS error,
  DROP COLUMN IF EXISTS warnings, DROP COLUMN IF EXISTS updated_at, DROP COLUMN IF EXISTS indexed_at;
