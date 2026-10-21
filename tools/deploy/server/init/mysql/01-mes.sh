#!/bin/bash
# MariaDB 首次初始化 (数据目录为空时由官方镜像执行一次): Demo MES 库 demo_mes + 只读账号 askdata_ro。
set -euo pipefail
mysql_root=(mariadb --default-character-set=utf8mb4 -uroot "-p${MARIADB_ROOT_PASSWORD}")

"${mysql_root[@]}" <<SQL
CREATE DATABASE IF NOT EXISTS demo_mes CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'askdata_ro'@'%' IDENTIFIED BY '${RO_PASSWORD}';
GRANT SELECT, SHOW VIEW ON demo_mes.* TO 'askdata_ro'@'%';
FLUSH PRIVILEGES;
SQL

echo "导入 Demo MES 数据…"
cat /demo/mes_schema.sql /demo/out/mes_data.sql | "${mysql_root[@]}" demo_mes
echo "MariaDB 初始化完成"
