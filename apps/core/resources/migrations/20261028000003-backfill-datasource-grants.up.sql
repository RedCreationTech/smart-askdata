-- 新增数据源现已自动授权给管理员与建模师；为升级前已登记的数据源补齐同等授权。
INSERT INTO askdata.datasource_grant (role_id, datasource_id)
SELECT r.id, d.id
FROM askdata.role r
JOIN askdata.datasource d ON d.tenant_id = r.tenant_id
WHERE r.code IN ('admin', 'modeler')
ON CONFLICT DO NOTHING;
