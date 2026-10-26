-- 示例药业 · QMS 质量反馈演示库 (PostgreSQL, database: demo_qms)
-- 虚构企业与数据, 仅用于开发与验收。数据由 demo/generate.py 生成。
-- 用于智治引擎指标 4 (跨源逻辑视图): 通过 order_no / product_id / batch_no 关联 ERP 与 MES。

CREATE TABLE field_feedback (
  feedback_id   VARCHAR(20) PRIMARY KEY,
  order_no      VARCHAR(30) NOT NULL,               -- ERP sales_order.order_no
  batch_no      VARCHAR(20) NULL,                   -- MES production_batch.batch_no
  product_id    INT NOT NULL,                       -- ERP product.product_id
  reported_at   DATE NOT NULL,
  severity      VARCHAR(4) NOT NULL,                -- 轻微 / 一般 / 严重
  symptom       VARCHAR(30) NOT NULL,               -- 包装破损 / 颗粒结块 / ...
  qty           INT NOT NULL,                       -- 受影响数量 (盒)
  handling_cost NUMERIC(12,2) NOT NULL              -- 处理成本 (元)
);

CREATE INDEX idx_feedback_order ON field_feedback(order_no);
CREATE INDEX idx_feedback_batch ON field_feedback(batch_no);
CREATE INDEX idx_feedback_reported ON field_feedback(reported_at);
