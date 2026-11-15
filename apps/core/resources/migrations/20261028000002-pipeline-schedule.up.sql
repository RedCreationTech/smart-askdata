CREATE TABLE IF NOT EXISTS askdata.data_pipeline_schedule (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id        bigint NOT NULL REFERENCES askdata.tenant(id),
  pipeline_id      bigint NOT NULL REFERENCES askdata.data_pipeline(id) ON DELETE CASCADE,
  interval_minutes int NOT NULL CHECK (interval_minutes BETWEEN 5 AND 10080),
  params           jsonb NOT NULL DEFAULT '{}'::jsonb,
  enabled          boolean NOT NULL DEFAULT true,
  next_run_at      timestamptz NOT NULL DEFAULT now(),
  last_started_at  timestamptz,
  last_finished_at timestamptz,
  last_status      text CHECK (last_status IN ('running','succeeded','failed')),
  last_error       text,
  last_row_count   bigint,
  run_count        bigint NOT NULL DEFAULT 0,
  created_by       bigint REFERENCES askdata.app_user(id),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, pipeline_id)
);
--;;
CREATE INDEX IF NOT EXISTS data_pipeline_schedule_due_idx
ON askdata.data_pipeline_schedule (enabled, next_run_at) WHERE enabled = true;
