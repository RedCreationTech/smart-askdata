-- 评测 (05 §2.8, 06 §3.8): 用例标题/多轮前序问题/比对规则, 结果里记录实际输出与耗时。
ALTER TABLE askdata.eval_case ADD COLUMN IF NOT EXISTS title text;
--;;
ALTER TABLE askdata.eval_case ADD COLUMN IF NOT EXISTS history jsonb NOT NULL DEFAULT '[]'::jsonb;
--;;
ALTER TABLE askdata.eval_case ADD COLUMN IF NOT EXISTS compare jsonb NOT NULL DEFAULT '{}'::jsonb;
--;;
ALTER TABLE askdata.eval_case ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();
--;;
ALTER TABLE askdata.eval_run ADD COLUMN IF NOT EXISTS notes text;
--;;
ALTER TABLE askdata.eval_result ADD COLUMN IF NOT EXISTS actual jsonb;
--;;
ALTER TABLE askdata.eval_result ADD COLUMN IF NOT EXISTS duration_ms int;
--;;
ALTER TABLE askdata.eval_result ADD COLUMN IF NOT EXISTS finished_at timestamptz NOT NULL DEFAULT now();
