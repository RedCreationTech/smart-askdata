"""指标4 4-C1 的万行级基准数据: 三个源各一张 ≥1 万行的关联表。

为什么不直接放大演示业务表: `qms.field_feedback`(154 行) 与 `mes.qc_inspection`(9,160 行)
被跨源向导、指标2/3 的验收同时引用, 放大它们会改掉那些证据的行数; 这里单独建
`bench_*` 基准表, 与业务表同库、同只读账号、同联邦通路, 但不改业务数据。

基准表 (固定随机种子, 可重复):
  erp  sales_order           14,646 行 (真实业务表, 参与 JOIN 的也是它)
  qms  bench_field_feedback  20,000 行, order_no/batch_no 取自 erp/mes 真实主键
  mes  bench_qc_inspection   60,000 行, batch_no 取自 mes.production_batch

运行 (需要 psycopg2 / pymysql): services/ai/.venv/bin/python tools/seed_perf_volume.py
幂等: 行数已达标就跳过, 不重复插入。
"""
from __future__ import annotations

import datetime as dt
import os
from contextlib import closing
import random

PG_ADMIN = {"host": os.environ.get("PERF_PG_HOST", "127.0.0.1"),
            "port": int(os.environ.get("PERF_PG_PORT", "55432")), "user": "postgres",
            "password": os.environ.get("PG_SUPER_PASSWORD", "askdata-local")}
MY_ADMIN = {"host": os.environ.get("PERF_MYSQL_HOST", "127.0.0.1"),
            "port": int(os.environ.get("PERF_MYSQL_PORT", "53306")), "user": "root",
            "password": os.environ.get("MYSQL_ROOT_PASSWORD", "askdata-local"),
            "database": "demo_mes", "charset": "utf8mb4"}
RO_USER = "askdata_ro"

FEEDBACK_ROWS = 20000
INSPECTION_ROWS = 60000
SEED = 20261028
SYMPTOMS = ["外观划痕", "标签错位", "封口不严", "数量短缺", "包装破损", "批号模糊", "温控异常"]
ITEMS = ["含量", "pH", "水分", "微生物限度", "溶出度"]


def pg_admin(dbname):
    import psycopg2
    return psycopg2.connect(**{**PG_ADMIN, "dbname": dbname})


def my_admin():
    import pymysql
    return pymysql.connect(**MY_ADMIN)


def ensure_feedback():
    rnd = random.Random(SEED)
    with closing(pg_admin("demo_erp")) as erp:
        with erp.cursor() as cur:
            cur.execute("SELECT order_no FROM sales_order ORDER BY order_id")
            orders = [r[0] for r in cur.fetchall()]
    with my_admin() as mes:
        with mes.cursor() as cur:
            cur.execute("SELECT batch_no FROM production_batch ORDER BY batch_no")
            batches = [r[0] for r in cur.fetchall()]

    with closing(pg_admin("demo_qms")) as conn:
        with conn.cursor() as cur:
            cur.execute("""CREATE TABLE IF NOT EXISTS bench_field_feedback (
                             feedback_id bigint PRIMARY KEY,
                             order_no    varchar(20) NOT NULL,
                             batch_no    varchar(20) NOT NULL,
                             severity    smallint NOT NULL,
                             qty         int NOT NULL,
                             symptom     varchar(40) NOT NULL,
                             reported_at timestamp NOT NULL)""")
            cur.execute("COMMENT ON TABLE bench_field_feedback IS "
                        "'4-C1 万行级基准表: 现场反馈, order_no 取自 erp.sales_order, batch_no 取自 mes.production_batch'")
            cur.execute("CREATE INDEX IF NOT EXISTS bench_feedback_order_idx ON bench_field_feedback (order_no)")
            cur.execute("CREATE INDEX IF NOT EXISTS bench_feedback_batch_idx ON bench_field_feedback (batch_no)")
            cur.execute("SELECT count(*) FROM bench_field_feedback")
            have = cur.fetchone()[0]
            if have != FEEDBACK_ROWS:
                cur.execute("TRUNCATE bench_field_feedback")
                base = dt.datetime(2026, 1, 1)
                rows = [(
                    i + 1,
                    orders[rnd.randrange(len(orders))],
                    batches[rnd.randrange(len(batches))],
                    rnd.randint(1, 3),
                    rnd.randint(1, 20),
                    SYMPTOMS[rnd.randrange(len(SYMPTOMS))],
                    base + dt.timedelta(minutes=rnd.randrange(60 * 24 * 270)),
                ) for i in range(FEEDBACK_ROWS)]
                from psycopg2.extras import execute_values
                execute_values(cur, "INSERT INTO bench_field_feedback "
                                    "(feedback_id, order_no, batch_no, severity, qty, symptom, reported_at) VALUES %s",
                               rows, page_size=5000)
            cur.execute(f"GRANT SELECT ON bench_field_feedback TO {RO_USER}")
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), count(DISTINCT order_no), count(DISTINCT batch_no) FROM bench_field_feedback")
            return cur.fetchone()


def ensure_inspection():
    rnd = random.Random(SEED + 1)
    with my_admin() as mes:
        with mes.cursor() as cur:
            cur.execute("SELECT batch_no FROM production_batch ORDER BY batch_no")
            batches = [r[0] for r in cur.fetchall()]
    with my_admin() as conn:
        with conn.cursor() as cur:
            cur.execute("""CREATE TABLE IF NOT EXISTS bench_qc_inspection (
                             inspection_id bigint PRIMARY KEY,
                             batch_no      varchar(20) NOT NULL,
                             test_item     varchar(20) NOT NULL,
                             result_value  decimal(10,3) NOT NULL,
                             is_pass       tinyint(1) NOT NULL,
                             inspected_at  datetime NOT NULL,
                             KEY bench_inspection_batch_idx (batch_no)) ENGINE=InnoDB
                           DEFAULT CHARSET=utf8mb4 COMMENT='4-C1 万行级基准表: 检验记录'""")
            cur.execute("SELECT count(*) FROM bench_qc_inspection")
            have = cur.fetchone()[0]
            if have != INSPECTION_ROWS:
                cur.execute("TRUNCATE bench_qc_inspection")
                base = dt.datetime(2026, 1, 1)
                rows = [(
                    i + 1,
                    batches[rnd.randrange(len(batches))],
                    ITEMS[i % len(ITEMS)],
                    round(rnd.uniform(80, 120), 3),
                    0 if rnd.random() < 0.08 else 1,
                    base + dt.timedelta(minutes=rnd.randrange(60 * 24 * 270)),
                ) for i in range(INSPECTION_ROWS)]
                cur.executemany("INSERT INTO bench_qc_inspection "
                                "(inspection_id, batch_no, test_item, result_value, is_pass, inspected_at) "
                                "VALUES (%s, %s, %s, %s, %s, %s)", rows)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), count(DISTINCT batch_no) FROM bench_qc_inspection")
            return cur.fetchone()


def main():
    fb = ensure_feedback()
    ins = ensure_inspection()
    with closing(pg_admin("demo_erp")) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM sales_order")
        orders = cur.fetchone()[0]
    print(f"erp.sales_order           {orders:>7} 行")
    print(f"qms.bench_field_feedback  {fb[0]:>7} 行 (订单 {fb[1]}, 批次 {fb[2]})")
    print(f"mes.bench_qc_inspection   {ins[0]:>7} 行 (批次 {ins[1]})")


if __name__ == "__main__":
    main()
