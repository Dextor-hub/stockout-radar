-- Feature table for the 7-day demand model.
-- Every lag and rolling window ends at least 7 days before the row's date, so
-- one model can forecast any of the next 7 days from the last known day
-- without feeding its own predictions back in. Rows run up to as_of + 7 days;
-- the future rows have NULL units_sold and are what we forecast.
CREATE OR REPLACE TABLE marts.ml_demand_features AS
WITH bounds AS (
    SELECT MAX(sales_date) AS as_of FROM marts.fct_daily_sales
),
spine AS (
    SELECT c.cal_date AS d, s.store_id, s.city, s.state, s.store_format,
           p.sku_id, p.category
    FROM staging.stg_calendar c
    CROSS JOIN staging.stg_stores s
    CROSS JOIN staging.stg_products p
    CROSS JOIN bounds b
    WHERE c.cal_date <= b.as_of + INTERVAL 7 DAY
),
promo AS (
    SELECT sp.d, sp.store_id, sp.sku_id, MAX(pr.discount_pct) AS discount_pct
    FROM spine sp
    JOIN staging.stg_promotions pr
      ON pr.city = sp.city AND pr.sku_id = sp.sku_id AND sp.d BETWEEN pr.start_date AND pr.end_date
    GROUP BY ALL
),
base AS (
    SELECT sp.*,
           f.units_sold,
           CAST(f.is_proxy_stockout AS INTEGER) AS stockout,
           COALESCE(pm.discount_pct, 0) AS discount_pct,
           rf.festival_name IS NOT NULL AS regional_festival
    FROM spine sp
    LEFT JOIN marts.fct_daily_sales f
      ON f.sales_date = sp.d AND f.store_id = sp.store_id AND f.sku_id = sp.sku_id
    LEFT JOIN promo pm
      ON pm.d = sp.d AND pm.store_id = sp.store_id AND pm.sku_id = sp.sku_id
    LEFT JOIN staging.stg_regional_festivals rf
      ON rf.fest_date = sp.d AND rf.state = sp.state
)
SELECT
    b.d AS feature_date,
    b.store_id, b.sku_id, b.city, b.store_format, b.category,
    b.units_sold,
    b.stockout,
    b.discount_pct,
    CAST(b.regional_festival AS INTEGER) AS regional_festival,
    c.weekday, c.month, CAST(c.is_weekend AS INTEGER) AS is_weekend,
    CAST(c.is_month_start AS INTEGER) AS is_month_start,
    CAST(c.is_diwali_window AS INTEGER) AS is_diwali_window,
    CAST(c.is_holi_window AS INTEGER) AS is_holi_window,
    CAST(c.is_eid_window AS INTEGER) AS is_eid_window,
    CAST(c.is_christmas_window AS INTEGER) AS is_christmas_window,
    c.days_to_diwali,
    LAG(b.units_sold, 7)  OVER w AS lag_7,
    LAG(b.units_sold, 14) OVER w AS lag_14,
    LAG(b.units_sold, 21) OVER w AS lag_21,
    LAG(b.units_sold, 28) OVER w AS lag_28,
    LAG(b.units_sold, 364) OVER w AS lag_364,
    LAG(b.stockout, 7) OVER w AS lag_7_stockout,
    AVG(b.units_sold) OVER (w ROWS BETWEEN 13 PRECEDING AND 7 PRECEDING) AS mean_7,
    AVG(b.units_sold) OVER (w ROWS BETWEEN 34 PRECEDING AND 7 PRECEDING) AS mean_28,
    AVG(b.units_sold) OVER (w ROWS BETWEEN 90 PRECEDING AND 7 PRECEDING) AS mean_84,
    STDDEV_SAMP(b.units_sold) OVER (w ROWS BETWEEN 34 PRECEDING AND 7 PRECEDING) AS std_28,
    SUM(b.stockout) OVER (w ROWS BETWEEN 34 PRECEDING AND 7 PRECEDING) AS stockout_days_28,
    -- year-ago level around the same date, to help with festivals that move
    AVG(b.units_sold) OVER (w ROWS BETWEEN 367 PRECEDING AND 361 PRECEDING) AS mean_7_last_year
FROM base b
JOIN staging.stg_calendar c ON c.cal_date = b.d
WINDOW w AS (PARTITION BY b.store_id, b.sku_id ORDER BY b.d);
