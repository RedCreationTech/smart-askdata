-- 基线迁移: 与 db/schema.sql 相同 (docs/design/04-data-model.md)。语句间以 --;; 分隔供 migratus 执行。
CREATE EXTENSION IF NOT EXISTS pgcrypto;
--;;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
--;;
CREATE SCHEMA IF NOT EXISTS askdata;
--;;
SET search_path = askdata, public;
--;;
CREATE TABLE tenant (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code        text NOT NULL UNIQUE,
  name        text NOT NULL,
  settings    jsonb NOT NULL DEFAULT '{}'::jsonb,   -- 财年起始月, 默认时间范围等
  created_at  timestamptz NOT NULL DEFAULT now()
);
--;;
CREATE TABLE app_user (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id     bigint NOT NULL REFERENCES tenant(id),
  username      text NOT NULL,
  display_name  text NOT NULL,
  email         text,
  password_hash text,                                   -- 对接 SSO 时为空
  attributes    jsonb NOT NULL DEFAULT '{}'::jsonb,     -- 行级策略变量, 如 {"regions":["华东大区"]}
  status        text NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
  created_at    timestamptz NOT NULL DEFAULT now(),
  last_login_at timestamptz,
  UNIQUE (tenant_id, username)
);
--;;
CREATE TABLE role (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id   bigint NOT NULL REFERENCES tenant(id),
  code        text NOT NULL,          -- admin / modeler / analyst / viewer / 自定义
  name        text NOT NULL,
  permissions text[] NOT NULL DEFAULT '{}',   -- 功能权限: ask, sql.view, export, model.edit, model.publish, datasource.manage, policy.manage, audit.read, eval.run
  UNIQUE (tenant_id, code)
);
--;;
CREATE TABLE user_role (
  user_id bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
  role_id bigint NOT NULL REFERENCES role(id) ON DELETE CASCADE,
  PRIMARY KEY (user_id, role_id)
);
--;;
CREATE TABLE datasource (
  id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id          bigint NOT NULL REFERENCES tenant(id),
  code               text NOT NULL,                      -- erp / mes, 语义层中引用
  name               text NOT NULL,
  type               text NOT NULL CHECK (type IN ('postgresql','mysql','oracle','sqlserver','clickhouse','duckdb_file')),
  conn               jsonb NOT NULL,                     -- host/port/database/user/options, 不含密码
  secret_ciphertext  bytea,                              -- 密码, 主密钥加密
  readonly_verified  boolean NOT NULL DEFAULT false,
  max_rows           int NOT NULL DEFAULT 50000,
  timeout_ms         int NOT NULL DEFAULT 30000,
  status             text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','active','error','disabled')),
  last_checked_at    timestamptz,
  last_error         text,
  created_by         bigint REFERENCES app_user(id),
  created_at         timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, code)
);
--;;
CREATE TABLE schema_table (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  datasource_id  bigint NOT NULL REFERENCES datasource(id) ON DELETE CASCADE,
  schema_name    text NOT NULL,
  table_name     text NOT NULL,
  table_type     text NOT NULL DEFAULT 'table',          -- table / view
  comment        text,
  row_estimate   bigint,
  introspected_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (datasource_id, schema_name, table_name)
);
--;;
CREATE TABLE schema_column (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  table_id     bigint NOT NULL REFERENCES schema_table(id) ON DELETE CASCADE,
  column_name  text NOT NULL,
  ordinal      int NOT NULL,
  data_type    text NOT NULL,
  nullable     boolean NOT NULL,
  is_pk        boolean NOT NULL DEFAULT false,
  fk_ref       text,                                     -- "schema.table.column", 由外键或推断
  comment      text,
  profile      jsonb,                                    -- distinct_count, null_ratio, min, max, samples
  UNIQUE (table_id, column_name)
);
--;;
CREATE TABLE sm_object (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id    bigint NOT NULL REFERENCES tenant(id),
  kind         text NOT NULL CHECK (kind IN ('dataset','relationship','dimension','metric','entity')),
  ref          text NOT NULL,                             -- ds.x / dim.x / metric.x / entity.x / rel.<from>__<to>[__role]
  label        text NOT NULL,
  definition   jsonb NOT NULL,
  description  text,
  owner        text,
  tags         text[] NOT NULL DEFAULT '{}',
  status       text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','ready','deprecated')),
  revision     int NOT NULL DEFAULT 1,                    -- 乐观锁
  updated_by   bigint REFERENCES app_user(id),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, ref)
);
--;;
CREATE INDEX sm_object_kind_idx ON sm_object (tenant_id, kind);
--;;
CREATE INDEX sm_object_label_trgm ON sm_object USING gin (label gin_trgm_ops);
--;;
CREATE TABLE sm_object_history (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  object_id   bigint NOT NULL REFERENCES sm_object(id) ON DELETE CASCADE,
  revision    int NOT NULL,
  definition  jsonb NOT NULL,
  changed_by  bigint REFERENCES app_user(id),
  changed_at  timestamptz NOT NULL DEFAULT now(),
  change_note text
);
--;;
CREATE TABLE sm_term (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id   bigint NOT NULL REFERENCES tenant(id),
  text        text NOT NULL,
  kind        text NOT NULL CHECK (kind IN ('synonym','value_alias','ambiguous')),
  target      jsonb NOT NULL,        -- "metric.x" | {"dim":..,"value":..} | ["metric.a","metric.b"]
  weight      real NOT NULL DEFAULT 1.0,
  source      text NOT NULL DEFAULT 'manual' CHECK (source IN ('manual','document','feedback','import')),
  status      text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','approved','rejected')),
  created_by  bigint REFERENCES app_user(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, text, target)
);
--;;
CREATE INDEX sm_term_text_trgm ON sm_term USING gin (text gin_trgm_ops);
--;;
CREATE TABLE sm_dimension_value (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id    bigint NOT NULL REFERENCES tenant(id),
  dim_ref      text NOT NULL,
  value        text NOT NULL,
  norm_value   text NOT NULL,          -- 小写, 全角转半角, 去空白
  pinyin       text,
  frequency    bigint,
  refreshed_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, dim_ref, value)
);
--;;
CREATE INDEX sm_dimension_value_norm_trgm ON sm_dimension_value USING gin (norm_value gin_trgm_ops);
--;;
CREATE TABLE model_release (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id     bigint NOT NULL REFERENCES tenant(id),
  version_label text NOT NULL,                     -- v12 / 2026.09.23-1
  snapshot      jsonb NOT NULL,                    -- {objects:[...], terms:[...], protocol:"1.0"}
  snapshot_hash text NOT NULL,
  notes         text,
  validation    jsonb NOT NULL,                    -- 发布校验结果
  eval_run_id   bigint,                            -- 发布前评测 (FK 在下方补)
  published_by  bigint REFERENCES app_user(id),
  published_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, version_label)
);
--;;
CREATE TABLE tenant_active_release (
  tenant_id    bigint PRIMARY KEY REFERENCES tenant(id),
  release_id   bigint NOT NULL REFERENCES model_release(id),
  switched_by  bigint REFERENCES app_user(id),
  switched_at  timestamptz NOT NULL DEFAULT now()
);
--;;
CREATE FUNCTION forbid_release_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' OR NEW.snapshot IS DISTINCT FROM OLD.snapshot THEN
    RAISE EXCEPTION 'model_release is immutable';
  END IF;
  RETURN NEW;
END $$;
--;;
CREATE TRIGGER model_release_immutable
  BEFORE UPDATE OR DELETE ON model_release
  FOR EACH ROW EXECUTE FUNCTION forbid_release_mutation();
--;;
CREATE TABLE datasource_grant (
  role_id        bigint NOT NULL REFERENCES role(id) ON DELETE CASCADE,
  datasource_id  bigint NOT NULL REFERENCES datasource(id) ON DELETE CASCADE,
  PRIMARY KEY (role_id, datasource_id)
);
--;;
CREATE TABLE metric_grant (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  role_id    bigint NOT NULL REFERENCES role(id) ON DELETE CASCADE,
  selector   text NOT NULL,          -- "metric.sales_revenue" | "tag:财务口径" | "*"
  effect     text NOT NULL DEFAULT 'allow' CHECK (effect IN ('allow','deny')),
  UNIQUE (role_id, selector)
);
--;;
CREATE TABLE row_policy (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id   bigint NOT NULL REFERENCES tenant(id),
  name        text NOT NULL,
  role_id     bigint REFERENCES role(id) ON DELETE CASCADE,   -- 为空 = 所有角色
  dim_ref     text NOT NULL,                                   -- dim.region
  op          text NOT NULL CHECK (op IN ('=','in')),
  value_expr  text NOT NULL,                                   -- "${user.regions}" 或字面量 JSON
  scope       jsonb NOT NULL DEFAULT '{}'::jsonb,                -- {"datasources":["erp"]}, 空 = 所有数据源
  exempt_role_ids bigint[] NOT NULL DEFAULT '{}',
  enabled     boolean NOT NULL DEFAULT true,
  created_at  timestamptz NOT NULL DEFAULT now()
);
--;;
CREATE TABLE column_policy (
  id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id bigint NOT NULL REFERENCES tenant(id),
  role_id   bigint REFERENCES role(id) ON DELETE CASCADE,
  dim_ref   text NOT NULL,
  mode      text NOT NULL CHECK (mode IN ('allow','mask','deny')),
  UNIQUE (tenant_id, role_id, dim_ref)
);
--;;
CREATE TABLE conversation (
  id          text PRIMARY KEY,                    -- conv_<ULID>
  tenant_id   bigint NOT NULL REFERENCES tenant(id),
  user_id     bigint NOT NULL REFERENCES app_user(id),
  title       text,
  pinned      boolean NOT NULL DEFAULT false,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  archived_at timestamptz
);
--;;
CREATE INDEX conversation_user_idx ON conversation (user_id, updated_at DESC);
--;;
CREATE TABLE query_run (
  id                   text PRIMARY KEY,           -- run_<ULID>
  tenant_id            bigint NOT NULL REFERENCES tenant(id),
  conversation_id      text REFERENCES conversation(id) ON DELETE SET NULL,
  user_id              bigint NOT NULL REFERENCES app_user(id),
  parent_run_id        text REFERENCES query_run(id),   -- 澄清/修改计划后的重跑
  question             text NOT NULL,
  normalized_question  text,
  release_id           bigint NOT NULL REFERENCES model_release(id),
  as_of                date NOT NULL,
  status               text NOT NULL CHECK (status IN ('running','succeeded','clarified','rejected','failed')),
  intent               text,
  plan_raw             jsonb,
  plan_approved        jsonb,
  plan_hash            text,
  evidence             jsonb,
  datasource_id        bigint REFERENCES datasource(id),
  sql_text             text,
  sql_params           jsonb,
  row_count            int,
  truncated            boolean,
  result_preview       jsonb,                      -- 前 200 行, 用于回看
  answer_text          text,
  chart_spec           jsonb,
  error                jsonb,                      -- {code, message, stage}
  timings              jsonb,                      -- {plan_ms, approve_ms, compile_ms, exec_ms, narrate_ms, total_ms}
  llm_calls            jsonb,                      -- [{node, model, prompt_version, context_hash, in_tokens, out_tokens, ms}]
  created_at           timestamptz NOT NULL DEFAULT now(),
  finished_at          timestamptz
);
--;;
CREATE INDEX query_run_conv_idx ON query_run (conversation_id, created_at);
--;;
CREATE INDEX query_run_user_idx ON query_run (tenant_id, user_id, created_at DESC);
--;;
CREATE INDEX query_run_status_idx ON query_run (tenant_id, status, created_at DESC);
--;;
CREATE INDEX query_run_plan_hash_idx ON query_run (plan_hash, as_of);
--;;
CREATE TABLE run_feedback (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id      text NOT NULL REFERENCES query_run(id) ON DELETE CASCADE,
  user_id     bigint NOT NULL REFERENCES app_user(id),
  rating      smallint NOT NULL CHECK (rating IN (-1, 1)),
  reasons     text[] NOT NULL DEFAULT '{}',      -- wrong_metric / wrong_time / wrong_filter / wrong_number / slow / other
  comment     text,
  correction  jsonb,                             -- 用户修改后的计划 patch, Phase 3 用于学习
  review_status text NOT NULL DEFAULT 'open' CHECK (review_status IN ('open','accepted','dismissed')),
  created_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (run_id, user_id)
);
--;;
CREATE TABLE kb_document (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id    bigint NOT NULL REFERENCES tenant(id),
  title        text NOT NULL,
  source_uri   text,
  mime_type    text,
  checksum     text NOT NULL,
  status       text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','parsed','indexed','failed','archived')),
  uploaded_by  bigint REFERENCES app_user(id),
  created_at   timestamptz NOT NULL DEFAULT now()
);
--;;
CREATE TABLE kb_chunk (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  document_id bigint NOT NULL REFERENCES kb_document(id) ON DELETE CASCADE,
  ordinal     int NOT NULL,
  content     text NOT NULL,
  metadata    jsonb NOT NULL DEFAULT '{}'::jsonb,
  -- embedding vector(1024),   -- Phase 3 启用 pgvector 后添加
  UNIQUE (document_id, ordinal)
);
--;;
CREATE TABLE eval_case (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id       bigint NOT NULL REFERENCES tenant(id),
  code            text NOT NULL,                  -- Q01..Q20
  question        text NOT NULL,
  as_user         text,                           -- 以哪个用户身份提问 (测权限)
  as_of           date NOT NULL,
  expected_intent text NOT NULL,
  expected_plan   jsonb,                          -- 关键字段断言
  golden_sql      text,                           -- 期望结果的黄金 SQL
  golden_datasource text,
  tolerance       real NOT NULL DEFAULT 0.0001,
  tags            text[] NOT NULL DEFAULT '{}',
  enabled         boolean NOT NULL DEFAULT true,
  UNIQUE (tenant_id, code)
);
--;;
CREATE TABLE eval_run (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id    bigint NOT NULL REFERENCES tenant(id),
  release_id   bigint REFERENCES model_release(id),
  workspace    boolean NOT NULL DEFAULT false,     -- true = 对未发布草稿评测
  status       text NOT NULL CHECK (status IN ('running','passed','failed','error')),
  summary      jsonb,                              -- {total, passed, by_tag}
  started_by   bigint REFERENCES app_user(id),
  started_at   timestamptz NOT NULL DEFAULT now(),
  finished_at  timestamptz
);
--;;
CREATE TABLE eval_result (
  eval_run_id  bigint NOT NULL REFERENCES eval_run(id) ON DELETE CASCADE,
  case_id      bigint NOT NULL REFERENCES eval_case(id) ON DELETE CASCADE,
  run_id       text REFERENCES query_run(id),
  passed       boolean NOT NULL,
  checks       jsonb NOT NULL,                     -- [{name:"intent", ok:true}, {name:"result", ok:false, diff:...}]
  PRIMARY KEY (eval_run_id, case_id)
);
--;;
ALTER TABLE model_release
  ADD CONSTRAINT model_release_eval_fk FOREIGN KEY (eval_run_id) REFERENCES eval_run(id);
--;;
CREATE TABLE audit_log (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id   bigint NOT NULL,
  at          timestamptz NOT NULL DEFAULT now(),
  actor_id    bigint,                              -- 系统动作为空
  actor_ip    inet,
  action      text NOT NULL,                       -- ask / plan.approve / plan.deny / sql.execute / guard.violation / model.publish / release.activate / datasource.* / policy.* / login
  object_type text,
  object_id   text,
  detail      jsonb NOT NULL DEFAULT '{}'::jsonb,
  trace_id    text
);
--;;
CREATE INDEX audit_log_at_idx ON audit_log (tenant_id, at DESC);
--;;
CREATE INDEX audit_log_action_idx ON audit_log (tenant_id, action, at DESC);
--;;
CREATE FUNCTION forbid_audit_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'audit_log is append-only';
END $$;
--;;
CREATE TRIGGER audit_log_append_only
  BEFORE UPDATE OR DELETE ON audit_log
  FOR EACH ROW EXECUTE FUNCTION forbid_audit_mutation();
--;;
INSERT INTO tenant (code, name) VALUES ('default', '默认租户');
--;;
INSERT INTO role (tenant_id, code, name, permissions) VALUES
  (1, 'admin',   '系统管理员', ARRAY['ask','sql.view','export','model.edit','model.publish','datasource.manage','policy.manage','audit.read','eval.run']),
  (1, 'modeler', '数据建模师', ARRAY['ask','sql.view','export','model.edit','model.publish','eval.run']),
  (1, 'analyst', '业务分析师', ARRAY['ask','sql.view','export']),
  (1, 'viewer',  '只读用户',   ARRAY['ask']);
