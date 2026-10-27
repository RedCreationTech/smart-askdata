-- 智治引擎 M6 (指标6): 拖拽编排 + 数据 API 自动发布。
-- 编排图 (DAG) 由前端拖拽生成, Core 编译为跨源 SQL (复用 M4 联邦引擎) 并冻结到发布快照。
CREATE TABLE IF NOT EXISTS askdata.data_pipeline (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id   bigint NOT NULL REFERENCES askdata.tenant(id),
  code        text NOT NULL,
  name        text NOT NULL,
  description text,
  graph       jsonb NOT NULL DEFAULT '{}'::jsonb,   -- {nodes:[{id,type,x,y,config}], edges:[{id,source,target,target_handle}]}
  sources     text[] NOT NULL DEFAULT '{}',         -- 编译出的数据源编码 (保存时由 AI Plane 校验)
  status      text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','active','disabled')),
  revision    int NOT NULL DEFAULT 1,
  created_by  bigint REFERENCES askdata.app_user(id),
  updated_by  bigint REFERENCES askdata.app_user(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, code)
);
--;;
CREATE INDEX IF NOT EXISTS data_pipeline_tenant_idx ON askdata.data_pipeline (tenant_id, id DESC);
--;;
-- 发布快照: 一个编排最多发布一个 API; 编辑编排不影响已发布版本, 重新发布才更新快照。
CREATE TABLE IF NOT EXISTS askdata.data_api (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id     bigint NOT NULL REFERENCES askdata.tenant(id),
  pipeline_id   bigint NOT NULL REFERENCES askdata.data_pipeline(id) ON DELETE CASCADE,
  slug          text NOT NULL,
  name          text NOT NULL,
  description   text,
  version       int NOT NULL DEFAULT 1,
  graph         jsonb NOT NULL,                     -- 发布时的编排图 (文档展示)
  sql_text      text NOT NULL,                      -- 发布时编译出的 SQL (调用时执行)
  sources       text[] NOT NULL DEFAULT '{}',
  params        jsonb NOT NULL DEFAULT '[]'::jsonb, -- [{name,type,required,default,description}]
  max_rows      int NOT NULL DEFAULT 1000,
  timeout_ms    int NOT NULL DEFAULT 30000,
  token_hash    text NOT NULL,                      -- SHA-256(token), 不保存明文
  token_prefix  text NOT NULL,
  status        text NOT NULL DEFAULT 'published' CHECK (status IN ('published','disabled')),
  call_count    bigint NOT NULL DEFAULT 0,
  last_called_at timestamptz,
  published_by  bigint REFERENCES askdata.app_user(id),
  published_at  timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, slug),
  UNIQUE (tenant_id, pipeline_id)
);
--;;
CREATE INDEX IF NOT EXISTS data_api_tenant_idx ON askdata.data_api (tenant_id, id DESC);
