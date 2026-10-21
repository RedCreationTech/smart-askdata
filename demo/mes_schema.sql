-- 示例药业 · MES/LIMS 演示库 (MySQL 8, database: demo_mes)
-- 虚构企业与数据, 仅用于开发与验收。数据由 demo/generate.py 生成。

CREATE TABLE material (
  product_id   INT PRIMARY KEY,                     -- 与 ERP product.product_id 一致 (跨源关系, Phase 2)
  product_name VARCHAR(40) NOT NULL,
  dosage_form  VARCHAR(10) NOT NULL                 -- 颗粒剂 / 片剂 / 软膏剂 / 胶囊剂
) COMMENT='物料主数据 (成品)';

CREATE TABLE production_line (
  line_id     INT PRIMARY KEY,
  line_name   VARCHAR(20) NOT NULL,
  workshop    VARCHAR(20) NOT NULL,
  dosage_form VARCHAR(10) NOT NULL
) COMMENT='产线';

CREATE TABLE production_batch (
  batch_no    VARCHAR(20) PRIMARY KEY,
  product_id  INT NOT NULL,
  line_id     INT NOT NULL,
  start_time  DATETIME NOT NULL,
  end_time    DATETIME NULL,                        -- 未完工为空
  planned_qty INT NOT NULL,                         -- 计划产量 (盒)
  output_qty  INT NULL,                             -- 实际产出 (盒)
  status      VARCHAR(12) NOT NULL,                 -- in_process / released (放行) / rejected (拒收)
  FOREIGN KEY (product_id) REFERENCES material(product_id),
  FOREIGN KEY (line_id) REFERENCES production_line(line_id),
  INDEX idx_batch_end (end_time)
) COMMENT='生产批次';

CREATE TABLE qc_inspection (
  inspection_id BIGINT PRIMARY KEY,
  batch_no      VARCHAR(20) NOT NULL,
  test_item     VARCHAR(20) NOT NULL,               -- 含量测定 / 水分 / 微生物限度 / 溶出度 / 性状 / 装量差异
  result_value  DECIMAL(10,3) NULL,
  spec_low      DECIMAL(10,3) NULL,
  spec_high     DECIMAL(10,3) NULL,
  is_pass       BOOLEAN NOT NULL,
  inspected_at  DATETIME NOT NULL,
  FOREIGN KEY (batch_no) REFERENCES production_batch(batch_no),
  INDEX idx_insp_time (inspected_at)
) COMMENT='LIMS 检验结果';

CREATE TABLE deviation (
  deviation_id VARCHAR(20) PRIMARY KEY,
  batch_no     VARCHAR(20) NOT NULL,
  level        VARCHAR(4) NOT NULL,                 -- 轻微 / 主要 / 重大
  category     VARCHAR(10) NOT NULL,                -- 设备 / 物料 / 工艺 / 人员 / 环境
  opened_at    DATETIME NOT NULL,
  closed_at    DATETIME NULL,
  FOREIGN KEY (batch_no) REFERENCES production_batch(batch_no)
) COMMENT='质量偏差';
