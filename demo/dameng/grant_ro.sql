-- 达梦演示库 (zz-dm-test 容器, 由 demo/generate_sources.py 的 LIMS 组灌数) 的只读账号。
-- 数据源接入 / 连接测试 / Schema 扫描 / 问数 / 联邦 都走它, 便于验收"只读验证"这一项。
-- 建库建表 (指标3) 用管理员账号的数据源, 见 tools/e2e_dameng_source.py 顶部说明。
-- 表名是小写加引号建的, 所以这里必须带引号写; 达梦的 JDBC 通道不执行 GRANT, 用 var/dm_load.clj 直接灌:
--   clojure -Sdeps '{:paths ["<本目录>/var"] :deps {com.dameng/DmJdbcDriver18 {:mvn/version "8.1.3.140"}}}' \
--     -J-Ddm.sql=demo/dameng/grant_ro.sql -M -m dm-load
CREATE USER "askdata_ro" IDENTIFIED BY "askdata_ro";
GRANT "PUBLIC" TO "askdata_ro";
GRANT SELECT ON "SYSDBA"."test_item" TO "askdata_ro";
GRANT SELECT ON "SYSDBA"."test_method" TO "askdata_ro";
GRANT SELECT ON "SYSDBA"."instrument" TO "askdata_ro";
GRANT SELECT ON "SYSDBA"."sample_receive" TO "askdata_ro";
GRANT SELECT ON "SYSDBA"."lab_task" TO "askdata_ro";
GRANT SELECT ON "SYSDBA"."lab_result" TO "askdata_ro";
GRANT SELECT ON "SYSDBA"."reagent_lot" TO "askdata_ro";
GRANT SELECT ON "SYSDBA"."oos_record" TO "askdata_ro";
GRANT SELECT ON "SYSDBA"."coc_release" TO "askdata_ro";
GRANT SELECT ON "SYSDBA"."tester_cert" TO "askdata_ro";
