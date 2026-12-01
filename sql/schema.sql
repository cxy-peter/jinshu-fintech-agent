-- 金枢 业务数据关系模型（产品、净值、周报、导入批次）
-- 参考 CS 122B Fabflix 的建表方式：主键、外键、按查询建索引、导入批次与拒绝明细分开存。
-- 用同一份 DDL 建 SQLite 内存库（线上）；语法按 MySQL 8 也能接受的子集编写（未在 MySQL 上实测）。

CREATE TABLE IF NOT EXISTS products (
  product_code   VARCHAR(64)  NOT NULL PRIMARY KEY,   -- 产品编码
  full_name      VARCHAR(200) NOT NULL,               -- 产品全称
  nature         VARCHAR(40)  NOT NULL,               -- 投资性质
  op_mode        VARCHAR(40)  NOT NULL,               -- 运作模式
  risk_level     VARCHAR(20)  NOT NULL,               -- 风险等级
  holding_term   VARCHAR(40)  NOT NULL,               -- 持有期限
  channel        VARCHAR(40)  NOT NULL,               -- 代销渠道
  currency       VARCHAR(20)  NOT NULL                -- 币种
);
-- 同口径筛选按这六个属性做等值连接
CREATE INDEX IF NOT EXISTS idx_products_peer ON products (nature, op_mode, risk_level, holding_term, channel, currency);

CREATE TABLE IF NOT EXISTS nav (
  product_code   VARCHAR(64)    NOT NULL,
  nav_date       DATE           NOT NULL,             -- 净值日期 YYYY-MM-DD
  cum_nav        DECIMAL(18, 6) NOT NULL,             -- 累计净值，必须为正
  PRIMARY KEY (product_code, nav_date),               -- 同一产品同一日只能一行
  FOREIGN KEY (product_code) REFERENCES products (product_code)
);

CREATE TABLE IF NOT EXISTS weekly_report (
  reg_code       VARCHAR(32)    NOT NULL,             -- 登记编码：文本，保留前导零
  name           VARCHAR(200)   NOT NULL,
  scale_wan      DECIMAL(20, 2),                      -- 规模万元
  period_return  DECIMAL(12, 8),                      -- 区间收益率（小数）；缺失为 NULL，不按 0
  data_date      DATE           NOT NULL,
  source_row     INTEGER        NOT NULL,             -- 原文件行号，用于回查
  PRIMARY KEY (reg_code, data_date)
);

CREATE TABLE IF NOT EXISTS import_batches (
  batch_id       VARCHAR(40)  NOT NULL PRIMARY KEY,
  file_name      VARCHAR(200) NOT NULL,
  rows_total     INTEGER      NOT NULL,
  rows_ok        INTEGER      NOT NULL,
  rows_rejected  INTEGER      NOT NULL,
  created_at     VARCHAR(40)  NOT NULL
);

CREATE TABLE IF NOT EXISTS import_rejections (
  batch_id       VARCHAR(40)  NOT NULL,
  source_row     INTEGER      NOT NULL,
  field_name     VARCHAR(64)  NOT NULL,
  reason         VARCHAR(200) NOT NULL,
  FOREIGN KEY (batch_id) REFERENCES import_batches (batch_id)
);
