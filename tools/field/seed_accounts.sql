-- Run only on the independently generated, competition-only metadata database.
BEGIN;
SET LOCAL search_path TO askdata, public;
INSERT INTO app_user (tenant_id,username,display_name,password_hash)
SELECT a.tenant_id, 'field_p3_' || lpad(i::text,3,'0'), '容量复测 ' || i, a.password_hash
FROM app_user a CROSS JOIN generate_series(1,400) i WHERE a.username='admin'
ON CONFLICT (tenant_id, username) DO NOTHING;
INSERT INTO user_role (user_id,role_id)
SELECT u.id,r.id FROM app_user u JOIN role r ON r.tenant_id=u.tenant_id AND r.code='modeler'
WHERE u.username ~ '^field_p3_[0-9]{3}$' ON CONFLICT DO NOTHING;
COMMIT;
