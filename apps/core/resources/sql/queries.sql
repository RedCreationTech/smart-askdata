-- HugSQL 查询 (https://www.hugsql.org/)。表结构见 db/schema.sql / resources/migrations。
-- jsonb 参数统一以 JSON 字符串传入并 CAST。

-- ============================================================ 语义发布
-- :name get-active-release :? :1
SELECT release_id FROM tenant_active_release WHERE tenant_id = :tenant_id

-- :name get-release :? :1
SELECT id, version_label, snapshot, snapshot_hash, published_at FROM model_release WHERE id = :id

-- :name list-releases :? :*
-- 附带该版本最近一次评测 (进行中的也算, 界面显示进度)
SELECT r.id, r.version_label, r.notes, r.snapshot_hash, r.published_at, r.activated_at, u.display_name AS published_by,
       (a.release_id = r.id) AS active,
       e.id AS eval_run_id, e.status AS eval_status, CAST(e.summary AS text) AS eval_summary
FROM model_release r
LEFT JOIN app_user u ON u.id = r.published_by
LEFT JOIN tenant_active_release a ON a.tenant_id = r.tenant_id
LEFT JOIN LATERAL (SELECT id, status, summary FROM eval_run WHERE release_id = r.id ORDER BY id DESC LIMIT 1) e ON true
WHERE r.tenant_id = :tenant_id ORDER BY r.id DESC

-- :name mark-release-activated! :! :n
UPDATE model_release SET activated_at = COALESCE(activated_at, now()) WHERE tenant_id = :tenant_id AND id = :id

-- :name get-release-snapshot :? :1
SELECT id, version_label, CAST(snapshot AS text) AS snapshot FROM model_release WHERE tenant_id = :tenant_id AND id = :id

-- :name insert-release! :<! :1
INSERT INTO model_release (tenant_id, version_label, snapshot, snapshot_hash, notes, validation, published_by)
VALUES (:tenant_id, :version_label, CAST(:snapshot AS jsonb), :snapshot_hash, :notes, CAST(:validation AS jsonb), :published_by)
RETURNING id

-- :name set-active-release! :! :n
INSERT INTO tenant_active_release (tenant_id, release_id, switched_by)
VALUES (:tenant_id, :release_id, :switched_by)
ON CONFLICT (tenant_id) DO UPDATE SET release_id = EXCLUDED.release_id, switched_by = EXCLUDED.switched_by, switched_at = now()

-- :name find-release-by-label :? :1
SELECT id FROM model_release WHERE tenant_id = :tenant_id AND version_label = :version_label

-- ============================================================ 用户与权限
-- :name get-user-by-username :? :1
SELECT id, tenant_id, username, display_name, password_hash, attributes, status FROM app_user
WHERE tenant_id = :tenant_id AND username = :username

-- :name get-user :? :1
SELECT id, tenant_id, username, display_name, attributes, status FROM app_user WHERE id = :id

-- :name get-user-roles :? :*
SELECT r.id, r.code, array_to_string(r.permissions, ',') AS permissions
FROM user_role ur JOIN role r ON r.id = ur.role_id WHERE ur.user_id = :user_id

-- :name upsert-user! :<! :1
INSERT INTO app_user (tenant_id, username, display_name, password_hash, attributes)
VALUES (:tenant_id, :username, :display_name, :password_hash, CAST(:attributes AS jsonb))
ON CONFLICT (tenant_id, username) DO UPDATE
  SET display_name = EXCLUDED.display_name, password_hash = EXCLUDED.password_hash, attributes = EXCLUDED.attributes
RETURNING id

-- :name add-user-role! :! :n
INSERT INTO user_role (user_id, role_id)
SELECT :user_id, id FROM role WHERE tenant_id = :tenant_id AND code = :role
ON CONFLICT DO NOTHING

-- :name touch-login! :! :n
UPDATE app_user SET last_login_at = now() WHERE id = :id

-- ============================================================ 数据源与授权
-- :name upsert-datasource! :<! :1
INSERT INTO datasource (tenant_id, code, name, type, conn, max_rows, timeout_ms, status, readonly_verified)
VALUES (:tenant_id, :code, :name, :type, CAST(:conn AS jsonb), :max_rows, :timeout_ms, 'active', false)
ON CONFLICT (tenant_id, code) DO UPDATE
  SET name = EXCLUDED.name, type = EXCLUDED.type, conn = EXCLUDED.conn, max_rows = EXCLUDED.max_rows,
      timeout_ms = EXCLUDED.timeout_ms
RETURNING id

-- :name list-datasources :? :*
SELECT id, code, name, type, conn, max_rows, timeout_ms, status, readonly_verified, last_checked_at
FROM datasource WHERE tenant_id = :tenant_id ORDER BY id

-- :name list-datasource-cards :? :*
-- 数据源管理列表: 不含密文, 附带已扫描的表数量
SELECT d.id, d.code, d.name, d.type, CAST(d.conn AS text) AS conn, d.max_rows, d.timeout_ms, d.status,
       d.readonly_verified, d.last_checked_at, d.last_error, d.created_at, (d.secret_ciphertext IS NOT NULL) AS has_password,
       (SELECT count(*) FROM schema_table t WHERE t.datasource_id = d.id) AS table_count,
       (SELECT max(t.introspected_at) FROM schema_table t WHERE t.datasource_id = d.id) AS introspected_at,
       (SELECT s.status FROM schema_scan s WHERE s.datasource_id = d.id ORDER BY s.id DESC LIMIT 1) AS scan_status
FROM datasource d WHERE d.tenant_id = :tenant_id ORDER BY d.id

-- :name expire-stale-scans! :! :n
-- 服务重启等原因留下的 “进行中” 扫描: 超过 30 分钟视为中断
UPDATE schema_scan SET status = 'failed', finished_at = now(), error = '扫描中断 (服务重启或超时)'
WHERE status = 'running' AND started_at < now() - interval '30 minutes'

-- :name insert-scan! :<! :1
INSERT INTO schema_scan (datasource_id, status, started_by) VALUES (:datasource_id, 'running', :started_by)
RETURNING id, datasource_id, status, started_at

-- :name finish-scan! :! :n
UPDATE schema_scan SET status = :status, finished_at = now(), summary = CAST(:summary AS jsonb),
       changes = CAST(:changes AS jsonb), impacts = CAST(:impacts AS jsonb), error = :error
WHERE id = :id

-- :name list-scans :? :*
SELECT s.id, s.datasource_id, s.status, s.started_at, s.finished_at, u.display_name AS started_by,
       CAST(s.summary AS text) AS summary, CAST(s.changes AS text) AS changes, CAST(s.impacts AS text) AS impacts, s.error
FROM schema_scan s LEFT JOIN app_user u ON u.id = s.started_by
WHERE s.datasource_id = :datasource_id ORDER BY s.id DESC LIMIT :limit

-- :name get-scan :? :1
SELECT s.id, s.datasource_id, s.status, s.started_at, s.finished_at, u.display_name AS started_by,
       CAST(s.summary AS text) AS summary, CAST(s.changes AS text) AS changes, CAST(s.impacts AS text) AS impacts, s.error
FROM schema_scan s LEFT JOIN app_user u ON u.id = s.started_by
WHERE s.datasource_id = :datasource_id AND s.id = :id

-- :name get-datasource :? :1
SELECT id, tenant_id, code, name, type, CAST(conn AS text) AS conn, max_rows, timeout_ms, status, readonly_verified,
       last_checked_at, last_error, (secret_ciphertext IS NOT NULL) AS has_password
FROM datasource WHERE tenant_id = :tenant_id AND id = :id

-- :name get-datasource-credential :? :1
-- 内部 JDBC 通道按编码取连接信息与密码密文 (主密钥在 Core 进程内解密, 密码不出进程)
SELECT id, tenant_id, code, name, type, CAST(conn AS text) AS conn, secret_ciphertext, status
FROM datasource WHERE tenant_id = :tenant_id AND code = :code

-- :name insert-datasource! :<! :1
INSERT INTO datasource (tenant_id, code, name, type, conn, secret_ciphertext, max_rows, timeout_ms, status, created_by)
VALUES (:tenant_id, :code, :name, :type, CAST(:conn AS jsonb), :secret, :max_rows, :timeout_ms, 'draft', :created_by)
RETURNING id

-- :name update-datasource! :! :n
UPDATE datasource SET name = :name, conn = CAST(:conn AS jsonb), max_rows = :max_rows, timeout_ms = :timeout_ms
WHERE tenant_id = :tenant_id AND id = :id

-- :name update-datasource-secret! :! :n
UPDATE datasource SET secret_ciphertext = :secret WHERE tenant_id = :tenant_id AND id = :id

-- :name set-datasource-check! :! :n
UPDATE datasource SET status = :status, readonly_verified = :readonly, last_checked_at = now(), last_error = :error
WHERE tenant_id = :tenant_id AND id = :id

-- :name grant-datasource-to-role! :! :n
INSERT INTO datasource_grant (role_id, datasource_id)
SELECT r.id, :datasource_id FROM role r WHERE r.tenant_id = :tenant_id AND r.code = :role
ON CONFLICT DO NOTHING

-- ============================================================ Schema 扫描结果
-- :name delete-datasource! :! :n
-- 表结构与授权随外键级联删除; 问数记录的 datasource_id 置空
DELETE FROM datasource WHERE tenant_id = :tenant_id AND id = :id

-- :name schema-snapshot :? :*
-- 上次扫描的表与字段 (重新扫描时对比表结构变化)
SELECT t.schema_name, t.table_name, c.column_name, c.data_type, c.is_pk
FROM schema_table t LEFT JOIN schema_column c ON c.table_id = t.id
WHERE t.datasource_id = :datasource_id

-- :name delete-schema! :! :n
DELETE FROM schema_table WHERE datasource_id = :datasource_id

-- :name insert-schema-table! :<! :1
INSERT INTO schema_table (datasource_id, schema_name, table_name, table_type, comment, row_estimate)
VALUES (:datasource_id, :schema_name, :table_name, :table_type, :comment, :row_estimate)
RETURNING id

-- :name insert-schema-column! :! :n
INSERT INTO schema_column (table_id, column_name, ordinal, data_type, nullable, is_pk, fk_ref, comment, profile)
VALUES (:table_id, :column_name, :ordinal, :data_type, :nullable, :is_pk, :fk_ref, :comment, CAST(:profile AS jsonb))

-- :name list-schema-tables :? :*
SELECT t.id, t.schema_name, t.table_name, t.table_type, t.comment, t.row_estimate, t.introspected_at,
       (SELECT count(*) FROM schema_column c WHERE c.table_id = t.id) AS column_count
FROM schema_table t JOIN datasource d ON d.id = t.datasource_id
WHERE d.tenant_id = :tenant_id AND t.datasource_id = :datasource_id
  AND (CAST(:q AS text) IS NULL OR t.table_name ILIKE '%' || :q || '%' OR t.comment ILIKE '%' || :q || '%')
ORDER BY t.schema_name, t.table_name

-- :name get-schema-table :? :1
SELECT t.id, t.datasource_id, t.schema_name, t.table_name, t.table_type, t.comment, t.row_estimate, t.introspected_at,
       d.code AS datasource_code, d.type AS datasource_type
FROM schema_table t JOIN datasource d ON d.id = t.datasource_id
WHERE d.tenant_id = :tenant_id AND t.id = :id

-- :name list-schema-table-index :? :*
-- 数据集页: 按 (数据源编码, schema, 表名) 找到扫描结果, 用于从字段添加维度
SELECT t.id, t.datasource_id, d.code AS datasource, t.schema_name, t.table_name, t.table_type, t.comment,
       CASE WHEN d.type IN ('postgresql','kingbase') THEN 'public'
            WHEN d.type = 'mysql' THEN d.conn->>'database' WHEN d.type = 'neo4j' THEN 'graph' END AS default_schema
FROM schema_table t JOIN datasource d ON d.id = t.datasource_id WHERE d.tenant_id = :tenant_id

-- :name list-schema-columns :? :*
SELECT id, table_id, column_name, ordinal, data_type, nullable, is_pk, fk_ref, comment, CAST(profile AS text) AS profile
FROM schema_column WHERE table_id IN (:v*:table_ids) ORDER BY table_id, ordinal

-- :name clear-datasource-grants! :! :n
DELETE FROM datasource_grant WHERE role_id IN (SELECT id FROM role WHERE tenant_id = :tenant_id)

-- :name add-datasource-grant! :! :n
INSERT INTO datasource_grant (role_id, datasource_id)
SELECT r.id, d.id FROM role r, datasource d
WHERE r.tenant_id = :tenant_id AND r.code = :role AND d.tenant_id = :tenant_id AND d.code = :datasource
ON CONFLICT DO NOTHING

-- :name datasource-grants :? :*
SELECT r.code AS role, d.code AS datasource
FROM datasource_grant g JOIN role r ON r.id = g.role_id JOIN datasource d ON d.id = g.datasource_id
WHERE r.tenant_id = :tenant_id

-- :name clear-metric-grants! :! :n
DELETE FROM metric_grant WHERE role_id IN (SELECT id FROM role WHERE tenant_id = :tenant_id)

-- :name add-metric-grant! :! :n
INSERT INTO metric_grant (role_id, selector, effect)
SELECT id, :selector, :effect FROM role WHERE tenant_id = :tenant_id AND code = :role
ON CONFLICT (role_id, selector) DO UPDATE SET effect = EXCLUDED.effect

-- :name metric-grants :? :*
SELECT r.code AS role, g.selector, g.effect FROM metric_grant g JOIN role r ON r.id = g.role_id
WHERE r.tenant_id = :tenant_id

-- :name clear-row-policies! :! :n
DELETE FROM row_policy WHERE tenant_id = :tenant_id

-- :name add-row-policy! :! :n
INSERT INTO row_policy (tenant_id, name, role_id, dim_ref, op, value_expr, scope)
VALUES (:tenant_id, :name, (SELECT id FROM role WHERE tenant_id = :tenant_id AND code = :role),
        :dim_ref, :op, :value_expr, CAST(:scope AS jsonb))

-- :name row-policies :? :*
SELECT p.id, p.name, r.code AS role, p.dim_ref, p.op, p.value_expr, p.scope, p.enabled,
       (SELECT coalesce(array_to_string(array_agg(x.code), ','), '') FROM role x WHERE x.id = ANY(p.exempt_role_ids)) AS exempt_roles
FROM row_policy p LEFT JOIN role r ON r.id = p.role_id
WHERE p.tenant_id = :tenant_id

-- :name column-policies :? :*
-- 列级策略 (03 §6.1): role 为空表示对所有角色
SELECT p.id, r.code AS role, p.dim_ref, p.mode
FROM column_policy p LEFT JOIN role r ON r.id = p.role_id
WHERE p.tenant_id = :tenant_id

-- ============================================================ 对话与问数
-- :name create-conversation! :! :n
INSERT INTO conversation (id, tenant_id, user_id, title) VALUES (:id, :tenant_id, :user_id, :title)

-- :name get-conversation :? :1
SELECT id, user_id, title, pinned, created_at, updated_at FROM conversation WHERE id = :id AND tenant_id = :tenant_id

-- :name list-conversations :? :*
SELECT id, title, pinned, created_at, updated_at FROM conversation
WHERE tenant_id = :tenant_id AND user_id = :user_id AND archived_at IS NULL
ORDER BY pinned DESC, updated_at DESC LIMIT 100

-- :name touch-conversation! :! :n
UPDATE conversation SET updated_at = now(), title = coalesce(title, :title) WHERE id = :id

-- :name insert-run! :! :n
INSERT INTO query_run (id, tenant_id, conversation_id, user_id, parent_run_id, question, release_id, as_of, status)
VALUES (:id, :tenant_id, :conversation_id, :user_id, :parent_run_id, :question, :release_id, CAST(:as_of AS date), 'running')

-- :name finish-run! :! :n
UPDATE query_run SET
  status = :status, intent = :intent, normalized_question = :normalized_question,
  plan_raw = CAST(:plan_raw AS jsonb), plan_approved = CAST(:plan_approved AS jsonb), plan_hash = :plan_hash,
  evidence = CAST(:evidence AS jsonb), datasource_id = (SELECT id FROM datasource WHERE tenant_id = :tenant_id AND code = :datasource),
  sql_text = :sql_text, sql_params = CAST(:sql_params AS jsonb), row_count = :row_count, truncated = :truncated,
  result_preview = CAST(:result_preview AS jsonb), answer_text = :answer_text, chart_spec = CAST(:chart_spec AS jsonb),
  error = CAST(:error AS jsonb), timings = CAST(:timings AS jsonb), llm_calls = CAST(:llm_calls AS jsonb),
  doc_answer = CAST(:doc_answer AS jsonb), finished_at = now()
WHERE id = :id

-- :name get-run :? :1
SELECT * FROM query_run WHERE id = :id AND tenant_id = :tenant_id

-- :name runs-by-conversation :? :*
SELECT id, parent_run_id, question, normalized_question, status, intent, plan_approved, answer_text, chart_spec,
       result_preview, row_count, truncated, error, doc_answer, created_at, finished_at
FROM query_run WHERE conversation_id = :conversation_id ORDER BY created_at

-- :name recent-plans :? :*
SELECT question, plan_approved FROM query_run
WHERE conversation_id = :conversation_id AND status = 'succeeded' AND plan_approved IS NOT NULL
ORDER BY created_at DESC LIMIT 3

-- :name insert-feedback! :! :n
INSERT INTO run_feedback (run_id, user_id, rating, reasons, comment)
VALUES (:run_id, :user_id, :rating, CAST(:reasons AS text[]), :comment)
ON CONFLICT (run_id, user_id) DO UPDATE SET rating = EXCLUDED.rating, reasons = EXCLUDED.reasons, comment = EXCLUDED.comment

-- ============================================================ 审计
-- :name audit! :! :n
INSERT INTO audit_log (tenant_id, actor_id, action, object_type, object_id, detail, trace_id)
VALUES (:tenant_id, :actor_id, :action, :object_type, :object_id, CAST(:detail AS jsonb), :trace_id)

-- :name audit-actions-for :? :*
SELECT action FROM audit_log WHERE tenant_id = :tenant_id AND object_id = :object_id ORDER BY id

-- ============================================================ 语义工作区
-- :name list-objects :? :*
SELECT id, kind, ref, label, owner, array_to_string(tags, ',') AS tags, status, revision, updated_at, definition
FROM sm_object
WHERE tenant_id = :tenant_id
  AND (CAST(:kind AS text) IS NULL OR kind = CAST(:kind AS text))
  AND (CAST(:q AS text) IS NULL OR label ILIKE '%' || CAST(:q AS text) || '%' OR ref ILIKE '%' || CAST(:q AS text) || '%')
ORDER BY kind, ref

-- :name get-object :? :1
SELECT id, kind, ref, label, definition, description, owner, array_to_string(tags, ',') AS tags, status, revision,
       updated_at, updated_by
FROM sm_object WHERE tenant_id = :tenant_id AND ref = :ref

-- :name insert-object! :<! :1
INSERT INTO sm_object (tenant_id, kind, ref, label, definition, description, owner, tags, status, updated_by)
VALUES (:tenant_id, :kind, :ref, :label, CAST(:definition AS jsonb), :description, :owner,
        CAST(:tags AS text[]), :status, :updated_by)
RETURNING id, revision

-- :name update-object! :<! :*
UPDATE sm_object
SET label = :label, definition = CAST(:definition AS jsonb), description = :description, owner = :owner,
    tags = CAST(:tags AS text[]), status = :status, revision = revision + 1, updated_by = :updated_by, updated_at = now()
WHERE tenant_id = :tenant_id AND ref = :ref AND revision = :revision
RETURNING id, revision

-- :name insert-object-history! :! :n
INSERT INTO sm_object_history (object_id, revision, definition, changed_by, change_note)
VALUES (:object_id, :revision, CAST(:definition AS jsonb), :changed_by, :change_note)

-- :name object-history :? :*
SELECT h.revision, h.definition, h.changed_at, h.change_note, u.display_name AS changed_by
FROM sm_object_history h JOIN sm_object o ON o.id = h.object_id LEFT JOIN app_user u ON u.id = h.changed_by
WHERE o.tenant_id = :tenant_id AND o.ref = :ref ORDER BY h.revision DESC LIMIT 50

-- :name mark-objects-ready! :! :n
UPDATE sm_object SET status = 'ready' WHERE tenant_id = :tenant_id AND status = 'draft'

-- :name count-objects :? :1
SELECT count(*) AS n FROM sm_object WHERE tenant_id = :tenant_id

-- :name list-terms :? :*
-- 进入快照/问数的同义词: 只取已生效的 (待审核的建议与已拒绝的不参与)。
-- target 可能是 JSON 字符串标量, kit-postgres 读取 jsonb 标量会失败, 因此转成 text 由应用解析
SELECT id, text, kind, CAST(target AS text) AS target, weight, source, status, created_at FROM sm_term
WHERE tenant_id = :tenant_id AND status = 'approved' ORDER BY text

-- :name list-terms-admin :? :*
-- 同义词管理页: 全部状态, 带创建人
SELECT t.id, t.text, t.kind, CAST(t.target AS text) AS target, t.weight, t.source, t.status, t.created_at,
       u.display_name AS created_by_name
FROM sm_term t LEFT JOIN app_user u ON u.id = t.created_by
WHERE t.tenant_id = :tenant_id ORDER BY t.status = 'approved', t.created_at DESC, t.text

-- :name update-term! :! :n
UPDATE sm_term SET text = :text, kind = :kind, target = CAST(:target AS jsonb), status = 'approved'
WHERE tenant_id = :tenant_id AND id = :id

-- :name set-term-status! :! :n
UPDATE sm_term SET status = :status WHERE tenant_id = :tenant_id AND id = :id

-- :name suggest-term! :<! :*
-- 来自问数反馈的建议: 已存在 (含已拒绝) 的不重复生成, 也不改变其状态
INSERT INTO sm_term (tenant_id, text, kind, target, source, status, created_by)
VALUES (:tenant_id, :text, :kind, CAST(:target AS jsonb), :source, 'draft', :created_by)
ON CONFLICT (tenant_id, text, target) DO NOTHING
RETURNING id

-- :name insert-term! :<! :1
INSERT INTO sm_term (tenant_id, text, kind, target, source, status, created_by)
VALUES (:tenant_id, :text, :kind, CAST(:target AS jsonb), :source, 'approved', :created_by)
ON CONFLICT (tenant_id, text, target) DO UPDATE SET status = 'approved', kind = EXCLUDED.kind
RETURNING id

-- :name delete-term! :! :n
DELETE FROM sm_term WHERE tenant_id = :tenant_id AND id = :id

-- :name delete-terms-for-target! :! :n
-- 废弃对象时清理直接指向它的同义词 (歧义词条列表留给校验提示)
DELETE FROM sm_term WHERE tenant_id = :tenant_id AND target = to_jsonb(CAST(:ref AS text))

-- :name get-term :? :1
SELECT id, text, kind, CAST(target AS text) AS target, status, source FROM sm_term WHERE tenant_id = :tenant_id AND id = :id

-- ---------------------------------------------------------------- 评测 (05 §2.8)
-- :name upsert-eval-case! :<! :1
INSERT INTO eval_case (tenant_id, code, title, question, as_user, as_of, history, expected_intent, expected_plan,
                       golden_sql, golden_datasource, tolerance, compare, tags, enabled, updated_at)
VALUES (:tenant_id, :code, :title, :question, :as_user, CAST(:as_of AS date), CAST(:history AS jsonb), :expected_intent,
        CAST(:expect AS jsonb), :golden_sql, :golden_datasource, :tolerance, CAST(:compare AS jsonb),
        CAST(:tags AS text[]), true, now())
ON CONFLICT (tenant_id, code) DO UPDATE SET
  title = EXCLUDED.title, question = EXCLUDED.question, as_user = EXCLUDED.as_user, as_of = EXCLUDED.as_of,
  history = EXCLUDED.history, expected_intent = EXCLUDED.expected_intent, expected_plan = EXCLUDED.expected_plan,
  golden_sql = EXCLUDED.golden_sql, golden_datasource = EXCLUDED.golden_datasource, tolerance = EXCLUDED.tolerance,
  compare = EXCLUDED.compare, tags = EXCLUDED.tags, updated_at = now()
RETURNING id, (xmax = 0) AS inserted

-- :name list-eval-cases :? :*
-- 每个用例带最近一次评测结果
SELECT c.id, c.code, c.title, c.question, c.as_user, c.as_of, CAST(c.history AS text) AS history, c.expected_intent,
       CAST(c.expected_plan AS text) AS expect, c.golden_sql, c.golden_datasource, CAST(c.compare AS text) AS compare,
       array_to_string(c.tags, ',') AS tags, c.enabled, c.updated_at,
       r.passed AS last_passed, r.eval_run_id AS last_eval_run_id, r.finished_at AS last_at
FROM eval_case c
LEFT JOIN LATERAL (SELECT passed, eval_run_id, finished_at FROM eval_result x WHERE x.case_id = c.id
                   ORDER BY x.finished_at DESC LIMIT 1) r ON true
WHERE c.tenant_id = :tenant_id ORDER BY c.code

-- :name delete-eval-case! :! :n
DELETE FROM eval_case WHERE tenant_id = :tenant_id AND id = :id

-- :name set-eval-case-enabled! :! :n
UPDATE eval_case SET enabled = :enabled, updated_at = now() WHERE tenant_id = :tenant_id AND id = :id

-- :name running-eval-run :? :1
SELECT id FROM eval_run WHERE tenant_id = :tenant_id AND status = 'running' AND started_at > now() - interval '1 hour'

-- :name insert-eval-run! :<! :1
INSERT INTO eval_run (tenant_id, release_id, workspace, status, summary, started_by, notes)
VALUES (:tenant_id, :release_id, false, 'running', CAST(:summary AS jsonb), :started_by, :notes)
RETURNING id

-- :name update-eval-run! :! :n
UPDATE eval_run SET status = :status, summary = CAST(:summary AS jsonb),
       finished_at = CASE WHEN :status = 'running' THEN NULL ELSE now() END
WHERE tenant_id = :tenant_id AND id = :id

-- :name list-eval-runs :? :*
SELECT e.id, e.release_id, r.version_label, e.status, CAST(e.summary AS text) AS summary, e.notes,
       u.display_name AS started_by_name, e.started_at, e.finished_at
FROM eval_run e LEFT JOIN model_release r ON r.id = e.release_id LEFT JOIN app_user u ON u.id = e.started_by
WHERE e.tenant_id = :tenant_id ORDER BY e.id DESC LIMIT 50

-- :name get-eval-run :? :1
SELECT e.id, e.release_id, r.version_label, e.status, CAST(e.summary AS text) AS summary, e.notes,
       u.display_name AS started_by_name, e.started_at, e.finished_at
FROM eval_run e LEFT JOIN model_release r ON r.id = e.release_id LEFT JOIN app_user u ON u.id = e.started_by
WHERE e.tenant_id = :tenant_id AND e.id = :id

-- :name insert-eval-result! :! :n
INSERT INTO eval_result (eval_run_id, case_id, run_id, passed, checks, actual, duration_ms)
VALUES (:eval_run_id, :case_id, :run_id, :passed, CAST(:checks AS jsonb), CAST(:actual AS jsonb), :duration_ms)

-- :name list-eval-results :? :*
SELECT x.case_id, c.code, c.title, c.question, c.as_user, array_to_string(c.tags, ',') AS tags, x.run_id, x.passed,
       CAST(x.checks AS text) AS checks, CAST(x.actual AS text) AS actual, x.duration_ms, x.finished_at
FROM eval_result x JOIN eval_case c ON c.id = x.case_id
WHERE x.eval_run_id = :eval_run_id ORDER BY c.code


-- ---------------------------------------------------------------- 管理: 用户与角色 (05 §2.7)
-- :name list-users-admin :? :*
SELECT u.id, u.username, u.display_name, u.email, CAST(u.attributes AS text) AS attributes, u.status,
       u.created_at, u.last_login_at,
       (SELECT coalesce(array_to_string(array_agg(r.code ORDER BY r.id), ','), '')
        FROM user_role ur JOIN role r ON r.id = ur.role_id WHERE ur.user_id = u.id) AS roles
FROM app_user u WHERE u.tenant_id = :tenant_id ORDER BY u.id

-- :name list-roles :? :*
SELECT r.id, r.code, r.name, array_to_string(r.permissions, ',') AS permissions,
       (SELECT count(*) FROM user_role ur WHERE ur.role_id = r.id) AS user_count
FROM role r WHERE r.tenant_id = :tenant_id ORDER BY r.id

-- :name insert-user! :<! :1
INSERT INTO app_user (tenant_id, username, display_name, email, password_hash, attributes, status)
VALUES (:tenant_id, :username, :display_name, :email, :password_hash, CAST(:attributes AS jsonb), :status)
RETURNING id

-- :name update-user! :! :n
UPDATE app_user SET display_name = :display_name, email = :email, attributes = CAST(:attributes AS jsonb), status = :status
WHERE tenant_id = :tenant_id AND id = :id

-- :name set-user-password! :! :n
UPDATE app_user SET password_hash = :password_hash WHERE tenant_id = :tenant_id AND id = :id

-- :name clear-user-roles! :! :n
DELETE FROM user_role WHERE user_id = :user_id

-- :name insert-role! :<! :1
INSERT INTO role (tenant_id, code, name, permissions) VALUES (:tenant_id, :code, :name, CAST(:permissions AS text[]))
RETURNING id

-- :name update-role! :! :n
UPDATE role SET name = :name, permissions = CAST(:permissions AS text[]) WHERE tenant_id = :tenant_id AND id = :id

-- ---------------------------------------------------------------- 管理: 数据权限
-- :name list-row-policies-admin :? :*
SELECT p.id, p.name, p.role_id, r.code AS role, p.dim_ref, p.op, p.value_expr, CAST(p.scope AS text) AS scope,
       array_to_string(p.exempt_role_ids, ',') AS exempt_role_ids, p.enabled, p.created_at
FROM row_policy p LEFT JOIN role r ON r.id = p.role_id WHERE p.tenant_id = :tenant_id ORDER BY p.id

-- :name insert-row-policy! :<! :1
INSERT INTO row_policy (tenant_id, name, role_id, dim_ref, op, value_expr, scope, exempt_role_ids, enabled)
VALUES (:tenant_id, :name, :role_id, :dim_ref, :op, :value_expr, CAST(:scope AS jsonb), CAST(:exempt_role_ids AS bigint[]), :enabled)
RETURNING id

-- :name update-row-policy! :! :n
UPDATE row_policy SET name = :name, role_id = :role_id, dim_ref = :dim_ref, op = :op, value_expr = :value_expr,
       scope = CAST(:scope AS jsonb), exempt_role_ids = CAST(:exempt_role_ids AS bigint[]), enabled = :enabled
WHERE tenant_id = :tenant_id AND id = :id

-- :name delete-row-policy! :! :n
DELETE FROM row_policy WHERE tenant_id = :tenant_id AND id = :id

-- :name list-column-policies-admin :? :*
SELECT p.id, p.role_id, r.code AS role, p.dim_ref, p.mode
FROM column_policy p LEFT JOIN role r ON r.id = p.role_id WHERE p.tenant_id = :tenant_id ORDER BY p.dim_ref, r.code NULLS FIRST

-- :name find-column-policy :? :1
-- 同一 (角色, 维度) 只有一条; role_id 为空 (所有角色) 时唯一约束不生效, 这里按 IS NOT DISTINCT FROM 查
SELECT id FROM column_policy
WHERE tenant_id = :tenant_id AND role_id IS NOT DISTINCT FROM CAST(:role_id AS bigint) AND dim_ref = :dim_ref

-- :name insert-column-policy! :<! :1
INSERT INTO column_policy (tenant_id, role_id, dim_ref, mode) VALUES (:tenant_id, :role_id, :dim_ref, :mode) RETURNING id

-- :name update-column-policy! :! :n
UPDATE column_policy SET role_id = :role_id, dim_ref = :dim_ref, mode = :mode WHERE tenant_id = :tenant_id AND id = :id

-- :name delete-column-policy! :! :n
DELETE FROM column_policy WHERE tenant_id = :tenant_id AND id = :id

-- :name list-metric-grants-admin :? :*
SELECT g.id, g.role_id, r.code AS role, g.selector, g.effect FROM metric_grant g JOIN role r ON r.id = g.role_id
WHERE r.tenant_id = :tenant_id ORDER BY r.id, g.selector

-- :name delete-metric-grant! :! :n
DELETE FROM metric_grant WHERE id = :id AND role_id IN (SELECT id FROM role WHERE tenant_id = :tenant_id)

-- :name remove-datasource-grant! :! :n
DELETE FROM datasource_grant
WHERE role_id = (SELECT id FROM role WHERE tenant_id = :tenant_id AND code = :role)
  AND datasource_id = (SELECT id FROM datasource WHERE tenant_id = :tenant_id AND code = :datasource)

-- ---------------------------------------------------------------- 管理: 审计与问数运营
-- :name list-audit :? :*
SELECT a.id, a.at, a.actor_id, u.display_name AS actor, a.action, a.object_type, a.object_id,
       CAST(a.detail AS text) AS detail, a.trace_id
FROM audit_log a LEFT JOIN app_user u ON u.id = a.actor_id
WHERE a.tenant_id = :tenant_id
  AND (CAST(:action AS text) IS NULL OR a.action = :action OR a.action LIKE CAST(:action AS text) || '.%')
  AND (CAST(:actor_id AS bigint) IS NULL OR a.actor_id = :actor_id)
  AND (CAST(:object_id AS text) IS NULL OR a.object_id = :object_id)
  AND (CAST(:from AS timestamptz) IS NULL OR a.at >= CAST(:from AS timestamptz))
  AND (CAST(:to AS timestamptz) IS NULL OR a.at < CAST(:to AS timestamptz))
ORDER BY a.id DESC LIMIT :limit OFFSET :offset

-- :name count-audit :? :1
SELECT count(*) AS n FROM audit_log a
WHERE a.tenant_id = :tenant_id
  AND (CAST(:action AS text) IS NULL OR a.action = :action OR a.action LIKE CAST(:action AS text) || '.%')
  AND (CAST(:actor_id AS bigint) IS NULL OR a.actor_id = :actor_id)
  AND (CAST(:object_id AS text) IS NULL OR a.object_id = :object_id)
  AND (CAST(:from AS timestamptz) IS NULL OR a.at >= CAST(:from AS timestamptz))
  AND (CAST(:to AS timestamptz) IS NULL OR a.at < CAST(:to AS timestamptz))

-- :name audit-action-names :? :*
SELECT DISTINCT action FROM audit_log WHERE tenant_id = :tenant_id ORDER BY action

-- :name list-problem-runs :? :*
-- 问数运营: 失败 / 拒答 / 澄清 / 差评; 评测产生的问答不算 (审计明细带 eval_run)
SELECT q.id, q.question, q.status, q.intent, q.created_at, q.as_of, u.id AS user_id, u.username, u.display_name,
       CAST(q.error AS text) AS error, q.answer_text, CAST(q.plan_raw AS text) AS plan_raw,
       f.rating, array_to_string(f.reasons, ',') AS reasons, f.comment, f.review_status
FROM query_run q
JOIN app_user u ON u.id = q.user_id
LEFT JOIN run_feedback f ON f.run_id = q.id
WHERE q.tenant_id = :tenant_id
  AND NOT EXISTS (SELECT 1 FROM audit_log a WHERE a.object_id = q.id AND a.action = 'ask' AND a.detail ->> 'eval_run' IS NOT NULL)
  AND (CASE CAST(:kind AS text)
         WHEN 'failed' THEN q.status = 'failed'
         WHEN 'rejected' THEN q.status = 'rejected'
         WHEN 'clarified' THEN q.status = 'clarified'
         WHEN 'disliked' THEN f.rating = -1
         ELSE (q.status IN ('failed', 'rejected', 'clarified') OR f.rating = -1) END)
  AND (CAST(:open_only AS boolean) IS NOT TRUE OR f.review_status IS NULL OR f.review_status = 'open')
  AND q.created_at >= now() - make_interval(days => CAST(:days AS int))
ORDER BY q.created_at DESC LIMIT 200

-- :name get-run-feedback :? :1
SELECT rating, array_to_string(reasons, ',') AS reasons, comment, review_status, created_at FROM run_feedback WHERE run_id = :run_id

-- :name set-feedback-review! :! :n
UPDATE run_feedback SET review_status = :review_status WHERE run_id = :run_id

-- ================================================================ 知识库 (01 §7)
-- :name insert-kb-document! :<! :1
INSERT INTO kb_document (tenant_id, title, file_name, mime_type, size_bytes, checksum, content, roles, tags, status, uploaded_by)
VALUES (:tenant_id, :title, :file_name, :mime_type, :size_bytes, :checksum, :content, CAST(:roles AS text[]),
        CAST(:tags AS text[]), 'pending', :uploaded_by)
RETURNING id

-- :name list-kb-documents :? :*
SELECT d.id, d.title, d.file_name, d.mime_type, d.size_bytes, d.status, array_to_string(d.roles, ',') AS roles,
       array_to_string(d.tags, ',') AS tags, d.chunk_count, d.char_count, d.page_count, d.error,
       CAST(d.warnings AS text) AS warnings, d.created_at, d.updated_at, d.indexed_at, d.uploaded_by,
       u.display_name AS uploaded_by_name
FROM kb_document d LEFT JOIN app_user u ON u.id = d.uploaded_by
WHERE d.tenant_id = :tenant_id AND d.status <> 'archived' ORDER BY d.id DESC

-- :name get-kb-document :? :1
SELECT d.id, d.title, d.file_name, d.mime_type, d.size_bytes, d.status, array_to_string(d.roles, ',') AS roles,
       array_to_string(d.tags, ',') AS tags, d.chunk_count, d.char_count, d.page_count, d.error,
       CAST(d.warnings AS text) AS warnings, d.checksum, d.created_at, d.updated_at, d.indexed_at, d.uploaded_by,
       u.display_name AS uploaded_by_name
FROM kb_document d LEFT JOIN app_user u ON u.id = d.uploaded_by
WHERE d.tenant_id = :tenant_id AND d.id = :id AND d.status <> 'archived'

-- :name get-kb-content :? :1
SELECT id, file_name, mime_type, content FROM kb_document WHERE tenant_id = :tenant_id AND id = :id AND status <> 'archived'

-- :name find-kb-checksum :? :1
SELECT id, title FROM kb_document WHERE tenant_id = :tenant_id AND checksum = :checksum AND status <> 'archived' LIMIT 1

-- :name set-kb-status! :! :n
-- 处理进度: pending (排队/解析中) → parsed (建索引中) → indexed (可检索) | failed
UPDATE kb_document SET status = :status, error = :error, updated_at = now(),
  chunk_count = coalesce(CAST(:chunk_count AS int), chunk_count), char_count = coalesce(CAST(:char_count AS int), char_count),
  page_count = coalesce(CAST(:page_count AS int), page_count), warnings = coalesce(CAST(:warnings AS jsonb), warnings),
  indexed_at = CASE WHEN CAST(:status AS text) = 'indexed' THEN now() ELSE indexed_at END
WHERE id = :id

-- :name update-kb-document! :! :n
UPDATE kb_document SET title = :title, roles = CAST(:roles AS text[]), tags = CAST(:tags AS text[]), updated_at = now()
WHERE tenant_id = :tenant_id AND id = :id

-- :name delete-kb-document! :! :n
DELETE FROM kb_document WHERE tenant_id = :tenant_id AND id = :id

-- :name delete-kb-chunks! :! :n
DELETE FROM kb_chunk WHERE document_id = :document_id

-- :name insert-kb-chunks! :! :n
-- rows 为 JSON 数组 [{ordinal, content, metadata}] (重新解析时先 delete-kb-chunks!, 同一事务)
INSERT INTO kb_chunk (document_id, ordinal, content, metadata)
SELECT :document_id, x.ordinal, x.content, coalesce(x.metadata, '{}'::jsonb)
FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS x(ordinal int, content text, metadata jsonb)

-- :name list-kb-chunks :? :*
SELECT id, ordinal, content, CAST(metadata AS text) AS metadata FROM kb_chunk
WHERE document_id = :document_id
  AND (CAST(:q AS text) IS NULL OR content ILIKE '%' || CAST(:q AS text) || '%')
ORDER BY ordinal LIMIT :limit

-- :name kb-chunks-of :? :*
SELECT c.id, c.document_id, d.title, c.ordinal, c.content, CAST(c.metadata AS text) AS metadata
FROM kb_chunk c JOIN kb_document d ON d.id = c.document_id
WHERE d.tenant_id = :tenant_id AND d.status = 'indexed' AND d.id IN (:v*:ids)
ORDER BY d.id, c.ordinal

-- :name kb-visible-ids :? :*
-- 用户可检索的文档: 已建好索引, 且未限定角色或与用户的角色有交集
SELECT id FROM kb_document
WHERE tenant_id = :tenant_id AND status = 'indexed'
  AND (cardinality(roles) = 0 OR roles && CAST(:roles AS text[]))
ORDER BY id

-- :name kb-titles :? :*
SELECT id, title, file_name FROM kb_document WHERE tenant_id = :tenant_id AND id IN (:v*:ids)

-- ================================================================ 跨源逻辑视图 (智治引擎 M4, 指标4)
-- :name list-logical-views :? :*
SELECT v.id, v.code, v.name, v.description, v.sql_text, array_to_string(v.sources, ',') AS sources,
       array_to_string(v.params, ',') AS params, v.max_rows, v.timeout_ms, v.status, v.revision,
       v.created_by, cu.display_name AS created_by_name, v.updated_by, uu.display_name AS updated_by_name,
       v.created_at, v.updated_at
FROM logical_view v
LEFT JOIN app_user cu ON cu.id = v.created_by
LEFT JOIN app_user uu ON uu.id = v.updated_by
WHERE v.tenant_id = :tenant_id ORDER BY v.id DESC

-- :name get-logical-view :? :1
SELECT v.id, v.code, v.name, v.description, v.sql_text, array_to_string(v.sources, ',') AS sources,
       array_to_string(v.params, ',') AS params, v.max_rows, v.timeout_ms, v.status, v.revision,
       v.created_by, cu.display_name AS created_by_name, v.updated_by, uu.display_name AS updated_by_name,
       v.created_at, v.updated_at
FROM logical_view v
LEFT JOIN app_user cu ON cu.id = v.created_by
LEFT JOIN app_user uu ON uu.id = v.updated_by
WHERE v.tenant_id = :tenant_id AND v.id = :id

-- :name get-logical-view-by-code :? :1
SELECT id, code FROM logical_view WHERE tenant_id = :tenant_id AND code = :code

-- :name insert-logical-view! :<! :1
INSERT INTO logical_view (tenant_id, code, name, description, sql_text, sources, params, max_rows, timeout_ms,
                          status, created_by, updated_by)
VALUES (:tenant_id, :code, :name, :description, :sql, CAST(:sources AS text[]), CAST(:params AS text[]),
        :max_rows, :timeout_ms, :status, :user_id, :user_id)
RETURNING id

-- :name update-logical-view! :! :n
UPDATE logical_view
SET name = :name, description = :description, sql_text = :sql, sources = CAST(:sources AS text[]),
    params = CAST(:params AS text[]), max_rows = :max_rows, timeout_ms = :timeout_ms, status = :status,
    revision = revision + 1, updated_by = :user_id, updated_at = now()
WHERE tenant_id = :tenant_id AND id = :id

-- :name delete-logical-view! :! :n
DELETE FROM logical_view WHERE tenant_id = :tenant_id AND id = :id


-- ================================================================ 编排与数据 API (智治引擎 M6, 指标6)
-- :name list-data-pipelines :? :*
SELECT p.id, p.code, p.name, p.description, array_to_string(p.sources, ',') AS sources, p.status, p.revision,
       p.created_by, cu.display_name AS created_by_name, p.updated_by, uu.display_name AS updated_by_name,
       p.created_at, p.updated_at,
       (SELECT count(*) FROM data_api a WHERE a.pipeline_id = p.id) AS api_count
FROM data_pipeline p
LEFT JOIN app_user cu ON cu.id = p.created_by
LEFT JOIN app_user uu ON uu.id = p.updated_by
WHERE p.tenant_id = :tenant_id ORDER BY p.id DESC

-- :name get-data-pipeline :? :1
SELECT p.id, p.code, p.name, p.description, CAST(p.graph AS text) AS graph,
       array_to_string(p.sources, ',') AS sources, p.status, p.revision,
       p.created_by, cu.display_name AS created_by_name, p.updated_by, uu.display_name AS updated_by_name,
       p.created_at, p.updated_at
FROM data_pipeline p
LEFT JOIN app_user cu ON cu.id = p.created_by
LEFT JOIN app_user uu ON uu.id = p.updated_by
WHERE p.tenant_id = :tenant_id AND p.id = :id

-- :name get-data-pipeline-by-code :? :1
SELECT id, code FROM data_pipeline WHERE tenant_id = :tenant_id AND code = :code

-- :name insert-data-pipeline! :<! :1
INSERT INTO data_pipeline (tenant_id, code, name, description, graph, sources, input_refs, status, created_by, updated_by)
VALUES (:tenant_id, :code, :name, :description, CAST(:graph AS jsonb), CAST(:sources AS text[]), CAST(:input_refs AS jsonb), :status,
        :user_id, :user_id)
RETURNING id

-- :name update-data-pipeline! :! :n
UPDATE data_pipeline
SET code = :code, name = :name, description = :description, graph = CAST(:graph AS jsonb),
    sources = CAST(:sources AS text[]), input_refs = CAST(:input_refs AS jsonb), status = :status, revision = revision + 1,
    updated_by = :user_id, updated_at = now()
WHERE tenant_id = :tenant_id AND id = :id

-- :name delete-data-pipeline! :! :n
DELETE FROM data_pipeline WHERE tenant_id = :tenant_id AND id = :id

-- :name list-data-apis :? :*
SELECT a.id, a.pipeline_id, p.code AS pipeline_code, a.slug, a.name, a.description, a.version,
       array_to_string(a.sources, ',') AS sources,
       CAST(a.params AS text) AS params, a.max_rows, a.timeout_ms, a.method, a.token_prefix, a.status,
       a.call_count, a.last_called_at, a.published_by, u.display_name AS published_by_name,
       a.published_at, a.updated_at
FROM data_api a
JOIN data_pipeline p ON p.id = a.pipeline_id
LEFT JOIN app_user u ON u.id = a.published_by
WHERE a.tenant_id = :tenant_id ORDER BY a.id DESC

-- :name get-data-api :? :1
SELECT a.id, a.pipeline_id, p.code AS pipeline_code, a.slug, a.name, a.description, a.version,
       CAST(a.graph AS text) AS graph, a.sql_text, array_to_string(a.sources, ',') AS sources,
       CAST(a.params AS text) AS params, a.max_rows, a.timeout_ms, a.method, a.token_prefix, a.status,
       a.call_count, a.last_called_at, a.published_by, u.display_name AS published_by_name,
       a.published_at, a.updated_at
FROM data_api a
JOIN data_pipeline p ON p.id = a.pipeline_id
LEFT JOIN app_user u ON u.id = a.published_by
WHERE a.tenant_id = :tenant_id AND a.id = :id

-- :name get-data-api-by-slug :? :1
-- 内部调用: 需要 token_hash 与执行快照
SELECT a.id, a.pipeline_id, a.slug, a.name, a.description, a.version, a.sql_text,
       array_to_string(a.sources, ',') AS sources, CAST(a.params AS text) AS params,
       a.max_rows, a.timeout_ms, a.method, a.token_hash, a.token_prefix, a.status, a.call_count,
       a.published_by, a.published_at
FROM data_api a WHERE a.tenant_id = :tenant_id AND a.slug = :slug

-- :name get-data-api-by-pipeline :? :1
SELECT id, slug, token_hash, token_prefix, version, status FROM data_api
WHERE tenant_id = :tenant_id AND pipeline_id = :pipeline_id

-- :name upsert-data-api! :<! :1
WITH published AS (
INSERT INTO data_api (tenant_id, pipeline_id, slug, name, description, version, graph, sql_text, sources,
                      params, max_rows, timeout_ms, method, token_hash, token_prefix, status, published_by)
VALUES (:tenant_id, :pipeline_id, :slug, :name, :description, 1, CAST(:graph AS jsonb), :sql_text,
        CAST(:sources AS text[]), CAST(:params AS jsonb), :max_rows, :timeout_ms, :method, :token_hash, :token_prefix,
        'published', :user_id)
ON CONFLICT (tenant_id, pipeline_id) DO UPDATE
SET slug = EXCLUDED.slug, name = EXCLUDED.name, description = EXCLUDED.description,
    version = data_api.version + 1, graph = EXCLUDED.graph, sql_text = EXCLUDED.sql_text,
    sources = EXCLUDED.sources, params = EXCLUDED.params, max_rows = EXCLUDED.max_rows,
    timeout_ms = EXCLUDED.timeout_ms, method = EXCLUDED.method, status = 'published', published_by = EXCLUDED.published_by,
    published_at = now(), updated_at = now()
RETURNING *
)
INSERT INTO data_api_release (api_id, version, pipeline_revision, slug, name, method, graph, sql_text, sources,
                              input_refs, published_by, published_at)
SELECT id, version, :pipeline_revision, slug, name, method, graph, sql_text, sources, CAST(:input_refs AS jsonb),
       published_by, published_at FROM published
RETURNING api_id AS id, version

-- :name update-data-api-token! :! :n
UPDATE data_api SET token_hash = :token_hash, token_prefix = :token_prefix, updated_at = now()
WHERE tenant_id = :tenant_id AND id = :id

-- :name set-data-api-status! :! :n
UPDATE data_api SET status = :status, updated_at = now() WHERE tenant_id = :tenant_id AND id = :id

-- :name touch-data-api! :! :n
UPDATE data_api SET call_count = call_count + 1, last_called_at = now() WHERE id = :id

-- ================================================================ 编排调度
-- :name get-pipeline-schedule :? :1
SELECT s.id, s.pipeline_id, s.interval_minutes, CAST(s.params AS text) AS params, s.enabled,
       s.next_run_at, s.last_started_at, s.last_finished_at, s.last_status, s.last_error,
       s.last_row_count, s.run_count, s.created_by, s.updated_at
FROM data_pipeline_schedule s
WHERE s.tenant_id = :tenant_id AND s.pipeline_id = :pipeline_id

-- :name upsert-pipeline-schedule! :<! :1
INSERT INTO data_pipeline_schedule (tenant_id, pipeline_id, interval_minutes, params, enabled, next_run_at, created_by)
VALUES (:tenant_id, :pipeline_id, :interval_minutes, CAST(:params AS jsonb), :enabled,
        now() + make_interval(mins => CAST(:interval_minutes AS integer)), :user_id)
ON CONFLICT (tenant_id, pipeline_id) DO UPDATE
SET interval_minutes = EXCLUDED.interval_minutes, params = EXCLUDED.params, enabled = EXCLUDED.enabled,
    next_run_at = CASE WHEN EXCLUDED.enabled THEN now() + make_interval(mins => EXCLUDED.interval_minutes)
                       ELSE data_pipeline_schedule.next_run_at END,
    created_by = EXCLUDED.created_by, updated_at = now()
RETURNING id

-- :name delete-pipeline-schedule! :! :n
DELETE FROM data_pipeline_schedule WHERE tenant_id = :tenant_id AND pipeline_id = :pipeline_id

-- :name list-due-pipeline-schedules :? :*
SELECT id, tenant_id, pipeline_id, interval_minutes, CAST(params AS text) AS params, created_by
FROM data_pipeline_schedule
WHERE enabled = true AND next_run_at <= now()
  AND (last_status IS DISTINCT FROM 'running'
       OR last_started_at < now() - interval '30 minutes')
ORDER BY next_run_at LIMIT 20

-- :name claim-pipeline-schedule! :<! :1
UPDATE data_pipeline_schedule
SET last_started_at = now(), last_status = 'running', last_error = NULL,
    next_run_at = now() + make_interval(mins => interval_minutes), updated_at = now()
WHERE id = :id AND enabled = true AND next_run_at <= now()
  AND (last_status IS DISTINCT FROM 'running'
       OR last_started_at < now() - interval '30 minutes')
RETURNING id, tenant_id, pipeline_id, interval_minutes, CAST(params AS text) AS params, created_by

-- :name finish-pipeline-schedule! :! :n
UPDATE data_pipeline_schedule
SET last_finished_at = now(), last_status = :status, last_error = :error,
    last_row_count = :row_count, run_count = run_count + 1, updated_at = now()
WHERE id = :id

-- :name archive-parse-document! :<! :1
INSERT INTO parse_document (tenant_id, owner_id, file_name, checksum, content, excerpt)
VALUES (:tenant_id, :owner_id, :file_name, :checksum, :content, :excerpt)
ON CONFLICT (tenant_id, owner_id, checksum, file_name) DO UPDATE
SET excerpt = CASE WHEN parse_document.excerpt = '' THEN EXCLUDED.excerpt ELSE parse_document.excerpt END
RETURNING id, file_name, checksum

-- :name record-parse-output! :! :n
INSERT INTO parse_document_output (document_id, datasource_id, schema_name, table_name, parse_mode, inserted_rows)
VALUES (:document_id, :datasource_id, :schema_name, :table_name, :parse_mode, :inserted_rows)

-- :name list-parse-documents :? :*
SELECT p.id, p.file_name, p.checksum, u.display_name AS owner, p.created_at, o.created_at AS imported_at, (p.excerpt <> '') AS has_excerpt, d.code AS datasource, o.schema_name, o.table_name, o.inserted_rows, o.parse_mode
FROM parse_document p JOIN app_user u ON u.id = p.owner_id
LEFT JOIN parse_document_output o ON o.document_id = p.id
LEFT JOIN datasource d ON d.id = o.datasource_id
WHERE p.tenant_id = :tenant_id AND p.owner_id = :owner_id
ORDER BY p.id DESC, o.created_at DESC

-- :name get-parse-original :? :1
SELECT file_name, content FROM parse_document
WHERE tenant_id = :tenant_id AND owner_id = :owner_id AND id = :id

-- :name get-parse-excerpt :? :1
SELECT excerpt FROM parse_document
WHERE tenant_id = :tenant_id AND owner_id = :owner_id AND id = :id

-- :name list-lineage-pipelines :? :*
SELECT p.id, p.name, p.code, p.status, p.revision, u.display_name AS owner, p.updated_at AS at,
       CAST(p.graph AS text) AS graph, CAST(p.input_refs AS text) AS refs
FROM data_pipeline p LEFT JOIN app_user u ON u.id = p.updated_by
WHERE p.tenant_id = :tenant_id AND p.sources <@ CAST(:allowed AS text[])

-- :name list-lineage-releases :? :*
SELECT r.id, r.api_id, a.pipeline_id, r.name, r.version, r.pipeline_revision, r.slug, r.method,
       r.version = a.version AS current, u.display_name AS owner, r.published_at AS at,
       CAST(r.graph AS text) AS graph, CAST(r.input_refs AS text) AS refs
FROM data_api_release r JOIN data_api a ON a.id = r.api_id LEFT JOIN app_user u ON u.id = r.published_by
WHERE a.tenant_id = :tenant_id AND a.status = 'published' AND r.sources <@ CAST(:allowed AS text[])

-- :name get-lineage-release :? :1
SELECT r.id, r.version, r.sql_text, array_to_string(r.sources, ',') AS sources, CAST(r.graph AS text) AS graph
FROM data_api_release r JOIN data_api a ON a.id = r.api_id
WHERE r.id = :id AND a.tenant_id = :tenant_id AND a.status = 'published'
  AND r.sources <@ CAST(:allowed AS text[])

-- :name list-lineage-calls :? :*
SELECT l.at, r.version, l.detail->>'row_count' AS row_count, l.detail->>'elapsed_ms' AS elapsed_ms,
       l.detail->>'auth_mode' AS auth_mode, l.detail->>'method' AS method, u.display_name AS caller_name
FROM data_api_release r JOIN data_api a ON a.id = r.api_id
JOIN audit_log l ON l.tenant_id = a.tenant_id AND l.action = 'data_api.call' AND l.object_type = 'data_api'
   AND l.object_id = CAST(a.id AS text) AND l.detail->>'version' = CAST(r.version AS text)
LEFT JOIN app_user u ON u.id = l.actor_id AND u.tenant_id = l.tenant_id
WHERE a.tenant_id = :tenant_id AND a.status = 'published' AND r.sources <@ CAST(:allowed AS text[])
  AND ((:kind = 'release' AND r.id = :id) OR (:kind = 'api' AND a.id = :id AND r.version = a.version))
ORDER BY l.at DESC, l.id DESC LIMIT 10
