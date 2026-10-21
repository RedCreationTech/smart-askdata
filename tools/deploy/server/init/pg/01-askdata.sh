#!/bin/bash
# PostgreSQL 首次初始化 (数据目录为空时由官方镜像执行一次):
# 元数据库 askdata (Core/AI Plane 用) + Demo ERP 库 demo_erp; askdata_ro 为只读账号。
set -euo pipefail
psql=(psql -v ON_ERROR_STOP=1 -q -X --username postgres)

"${psql[@]}" --dbname postgres <<SQL
CREATE ROLE askdata LOGIN PASSWORD '${ASKDATA_DB_PASSWORD}';
CREATE ROLE askdata_ro LOGIN PASSWORD '${RO_PASSWORD}';
ALTER ROLE askdata_ro SET default_transaction_read_only = on;
CREATE DATABASE askdata OWNER askdata;
CREATE DATABASE demo_erp;
SQL

"${psql[@]}" --dbname askdata <<'SQL'
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS vector;
SQL

echo "导入 Demo ERP 数据…"
cat /demo/erp_schema.sql /demo/out/erp_data.sql | "${psql[@]}" --dbname demo_erp
"${psql[@]}" --dbname demo_erp <<'SQL'
GRANT CONNECT ON DATABASE demo_erp TO askdata_ro;
GRANT USAGE ON SCHEMA public TO askdata_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO askdata_ro;
SQL
echo "PostgreSQL 初始化完成"
