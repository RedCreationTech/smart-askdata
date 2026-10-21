-- 发布前评测 (06 §3.6): 发布可以先生成 “候选版本” (不激活), 评测后再激活。
-- activated_at = 第一次被激活的时间; 为空表示从未生效过的候选版本。已有版本发布时即激活。
ALTER TABLE askdata.model_release ADD COLUMN IF NOT EXISTS activated_at timestamptz;
--;;
UPDATE askdata.model_release SET activated_at = published_at WHERE activated_at IS NULL;
