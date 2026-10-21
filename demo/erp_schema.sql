-- 示例药业 · ERP/CRM 演示库 (PostgreSQL, database: demo_erp)
-- 虚构企业与数据, 仅用于开发与验收。数据由 demo/generate.py 生成。

CREATE TABLE region (
  region_id    int PRIMARY KEY,
  region_name  varchar(20) NOT NULL UNIQUE,       -- 华东大区 / 华南大区 / 华北大区 / 华中大区 / 西南大区
  manager_name varchar(20) NOT NULL
);
COMMENT ON TABLE region IS '销售大区';

CREATE TABLE product_category (
  category_id   int PRIMARY KEY,
  category_name varchar(20) NOT NULL UNIQUE       -- 感冒类 / 消化类 / 皮肤类 / 心脑血管类
);
COMMENT ON TABLE product_category IS '产品线';

CREATE TABLE product (
  product_id   int PRIMARY KEY,
  product_code varchar(20) NOT NULL UNIQUE,
  product_name varchar(40) NOT NULL,
  category_id  int NOT NULL REFERENCES product_category(category_id),
  spec         varchar(40) NOT NULL,                -- 规格, 如 10g*9袋
  is_otc       boolean NOT NULL,
  list_price   numeric(10,2) NOT NULL,              -- 出厂指导价 (不含税, 元/盒)
  std_cost     numeric(10,2) NOT NULL               -- 标准成本 (元/盒)
);

CREATE TABLE customer (
  customer_id    int PRIMARY KEY,
  customer_name  varchar(60) NOT NULL,
  customer_type  varchar(10) NOT NULL,              -- 等级医院 / 基层医疗 / 连锁药店 / 单体药店 / 医药商业
  hospital_level varchar(4),                        -- 三级 / 二级 / 一级, 非医院为空
  province       varchar(10) NOT NULL,
  city           varchar(10) NOT NULL,
  region_id      int NOT NULL REFERENCES region(region_id),
  created_date   date NOT NULL
);

CREATE TABLE sales_rep (
  rep_id    int PRIMARY KEY,
  rep_name  varchar(20) NOT NULL,
  region_id int NOT NULL REFERENCES region(region_id),
  hire_date date NOT NULL
);

CREATE TABLE sales_order (
  order_id    bigint PRIMARY KEY,
  order_no    varchar(20) NOT NULL UNIQUE,
  order_date  date NOT NULL,
  customer_id int NOT NULL REFERENCES customer(customer_id),
  rep_id      int NOT NULL REFERENCES sales_rep(rep_id),
  status      varchar(12) NOT NULL                  -- completed / cancelled / pending
);
CREATE INDEX sales_order_date_idx ON sales_order (order_date);

CREATE TABLE sales_order_line (
  line_id         bigint PRIMARY KEY,
  order_id        bigint NOT NULL REFERENCES sales_order(order_id),
  product_id      int NOT NULL REFERENCES product(product_id),
  qty             int NOT NULL,                     -- 盒
  unit_price      numeric(10,2) NOT NULL,           -- 成交单价 (不含税)
  amount_excl_tax numeric(14,2) NOT NULL,
  tax_amount      numeric(14,2) NOT NULL,           -- 13% 增值税
  cost_amount     numeric(14,2) NOT NULL            -- 标准成本 × 数量
);
CREATE INDEX sales_order_line_order_idx ON sales_order_line (order_id);

CREATE TABLE return_order (
  return_id       bigint PRIMARY KEY,
  line_id         bigint NOT NULL REFERENCES sales_order_line(line_id),
  return_date     date NOT NULL,
  qty             int NOT NULL,
  amount_excl_tax numeric(14,2) NOT NULL,
  reason          varchar(20) NOT NULL              -- 近效期 / 包装破损 / 质量投诉 / 滞销
);

CREATE TABLE sales_target (
  target_month  date NOT NULL,                      -- 每月 1 日
  region_id     int NOT NULL REFERENCES region(region_id),
  category_id   int NOT NULL REFERENCES product_category(category_id),
  target_amount numeric(14,2) NOT NULL,             -- 不含税销售目标
  PRIMARY KEY (target_month, region_id, category_id)
);
