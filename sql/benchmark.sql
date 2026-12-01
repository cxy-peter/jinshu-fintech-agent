-- 同口径产品区间收益率与最大回撤（窗口函数）
-- 参数：:target 目标产品编码，:start / :end 观察起止日（含）
WITH target AS (
  SELECT * FROM products WHERE product_code = :target
),
peers AS (                                   -- 六个属性完全相同的产品（含目标本身）
  SELECT p.product_code, p.full_name
  FROM products p JOIN target t
    ON p.nature = t.nature AND p.op_mode = t.op_mode AND p.risk_level = t.risk_level
   AND p.holding_term = t.holding_term AND p.channel = t.channel AND p.currency = t.currency
),
series AS (                                  -- 观察区间内的净值，附带首值、末值和截至当日的最高值
  SELECT n.product_code, n.nav_date, n.cum_nav,
         FIRST_VALUE(n.cum_nav) OVER w_all AS first_nav,
         LAST_VALUE(n.cum_nav)  OVER w_all AS last_nav,
         MIN(n.nav_date) OVER (PARTITION BY n.product_code) AS first_date,
         MAX(n.nav_date) OVER (PARTITION BY n.product_code) AS last_date,
         MAX(n.cum_nav) OVER (PARTITION BY n.product_code ORDER BY n.nav_date
                              ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS running_peak
  FROM nav n JOIN peers USING (product_code)
  WHERE n.nav_date BETWEEN :start AND :end
  WINDOW w_all AS (PARTITION BY n.product_code ORDER BY n.nav_date
                   ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)
)
SELECT p.product_code                              AS 产品编码,
       p.full_name                                 AS 产品全称,
       MAX(s.last_nav) / MAX(s.first_nav) - 1      AS 区间收益率,
       MAX(1 - s.cum_nav / s.running_peak)         AS 最大回撤,
       MIN(s.first_date)                           AS 首个净值日,
       MAX(s.last_date)                            AS 最后净值日,
       COUNT(*)                                    AS 净值天数
FROM peers p LEFT JOIN series s USING (product_code)
GROUP BY p.product_code, p.full_name
ORDER BY p.product_code;
