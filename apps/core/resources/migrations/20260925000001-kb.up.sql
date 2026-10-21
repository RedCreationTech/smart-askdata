-- 知识库 (01 §7, ADR-019): 上传的资料 (原文件 + 解析出的片段), 可见范围按角色; 问数时的文档回答记在 query_run.doc_answer。
ALTER TABLE askdata.kb_document
  ADD COLUMN IF NOT EXISTS file_name   text,
  ADD COLUMN IF NOT EXISTS size_bytes  bigint,
  ADD COLUMN IF NOT EXISTS content     bytea,                        -- 原文件 (≤ 20 MB), 重新解析与下载用
  ADD COLUMN IF NOT EXISTS roles       text[] NOT NULL DEFAULT '{}', -- 可见角色; 空 = 所有能问数的用户
  ADD COLUMN IF NOT EXISTS tags        text[] NOT NULL DEFAULT '{}',
  ADD COLUMN IF NOT EXISTS chunk_count int NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS char_count  int,
  ADD COLUMN IF NOT EXISTS page_count  int,                          -- PDF 页数 / Excel 工作表数 / PPT 幻灯片数
  ADD COLUMN IF NOT EXISTS error       text,
  ADD COLUMN IF NOT EXISTS warnings    jsonb,
  ADD COLUMN IF NOT EXISTS updated_at  timestamptz NOT NULL DEFAULT now(),
  ADD COLUMN IF NOT EXISTS indexed_at  timestamptz;
--;;
CREATE INDEX IF NOT EXISTS kb_document_tenant_idx ON askdata.kb_document (tenant_id, id DESC);
--;;
CREATE INDEX IF NOT EXISTS kb_document_checksum_idx ON askdata.kb_document (tenant_id, checksum);
--;;
-- 问数时的文档回答: {mode, text, sources} 或拒答时附的相关资料 {mode: related, sources}
ALTER TABLE askdata.query_run ADD COLUMN IF NOT EXISTS doc_answer jsonb;
--;;
UPDATE askdata.role SET permissions = array_append(permissions, 'kb.manage')
WHERE code IN ('admin', 'modeler') AND NOT ('kb.manage' = ANY(permissions));
