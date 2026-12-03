-- 智治引擎 1-D2: 新增第 6 种数据源类型 SQLite 单文件库。
-- 核心链路 (连接测试/元数据采集/数据预览/DDL 编译) 没有为它写任何分支: 类型只在
-- 连接器注册表 (services/ai/askdata/connectors/__init__.py)、Core 的类型表与这条约束里登记。
ALTER TABLE askdata.datasource DROP CONSTRAINT IF EXISTS datasource_type_check;
--;;
ALTER TABLE askdata.datasource ADD CONSTRAINT datasource_type_check
  CHECK (type IN ('postgresql','mysql','dameng','kingbase','neo4j','sqlite','oracle','sqlserver','clickhouse','duckdb_file'));
