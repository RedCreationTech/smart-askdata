-- 向量检索表 (04 §2.7): 派生缓存, 可随时删除重建。
-- AI Plane 在加载 Release 时自动执行同样的 CREATE TABLE IF NOT EXISTS; 这里供 DBA 预建与授权参考。
-- 前提: 超级用户执行 CREATE EXTENSION IF NOT EXISTS vector;  (pgvector ≥ 0.5)

CREATE TABLE IF NOT EXISTS askdata.vec_embedding (
  model      text NOT NULL,                  -- 向量模型, 如 BAAI/bge-small-zh-v1.5
  text_hash  text NOT NULL,                  -- sha256(model || 0x00 || text)
  text       text NOT NULL,
  embedding  vector NOT NULL,                -- 已 L2 归一化, 用 <=> (余弦距离) 检索
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (model, text_hash)
);

CREATE TABLE IF NOT EXISTS askdata.vec_doc (
  release_id bigint NOT NULL,                -- 对应 model_release.id
  model      text NOT NULL,
  kind       text NOT NULL,                  -- metric | dimension | value
  ref        text NOT NULL,                  -- 指标/维度 ref; value 时为所属维度
  vals       jsonb NOT NULL DEFAULT '[]',    -- value 时的存储值
  text       text NOT NULL,
  source     text NOT NULL,                  -- label | synonym | value | value_label | value_alias
  text_hash  text NOT NULL
);
CREATE INDEX IF NOT EXISTS vec_doc_release_idx ON askdata.vec_doc (release_id, model, kind);

-- 生产: AI Plane 账号对元数据库只读, 仅这两张派生表可写
-- GRANT SELECT, INSERT, DELETE ON askdata.vec_embedding, askdata.vec_doc TO askdata_ai;
