-- Stockout radar: for every store x SKU, will stock on hand plus trucks already
-- on the road last until the store's next regular delivery?
--
-- First version flagged any pair whose projected stock hit zero within 7 days.
-- That flagged 58% of pairs and was right only about a quarter of the time,
-- because most of those pairs get refilled by the store's normal twice-weekly
-- order. So the risk level now asks: does it run out BEFORE the next truck
-- (next stock-review day + 3 days lead time) can arrive?
CREATE OR REPLACE TABLE marts.stockout_risk AS
WITH as_of AS (
    SELECT MAX(as_of_date) AS as_of FROM ml.forecast_daily
),
next_truck AS (   -- earliest arrival of an order placed at the next review day
    SELECT s.store_id, MIN(d.forecast_date) + INTERVAL 3 DAY AS next_delivery_date
    FROM staging.stg_stores s
    JOIN (SELECT DISTINCT forecast_date FROM ml.forecast_daily) d
      ON list_contains(string_split(CAST(s.review_days AS VARCHAR), ','),
                       CAST(isodow(d.forecast_date) - 1 AS VARCHAR))
    GROUP BY s.store_id
),
stock AS (
    SELECT i.store_id, i.sku_id, i.on_hand_units
    FROM staging.stg_inventory_daily i, as_of
    WHERE i.inv_date = as_of.as_of
),
inbound AS (   -- orders placed but not yet arrived, by expected arrival day
    SELECT r.store_id, r.sku_id, r.expected_arrival_date AS d, SUM(r.ordered_units) AS units
    FROM staging.stg_replenishment r, as_of
    WHERE r.order_date <= as_of.as_of AND r.expected_arrival_date > as_of.as_of
    GROUP BY ALL
),
daily AS (
    SELECT f.store_id, f.sku_id, f.forecast_date, f.forecast_units,
           COALESCE(ib.units, 0) AS inbound_units,
           SUM(f.forecast_units) OVER w AS cum_forecast,
           SUM(COALESCE(ib.units, 0)) OVER w AS cum_inbound,
           ROW_NUMBER() OVER w AS day_n
    FROM ml.forecast_daily f
    LEFT JOIN inbound ib ON ib.store_id = f.store_id AND ib.sku_id = f.sku_id AND ib.d = f.forecast_date
    WINDOW w AS (PARTITION BY f.store_id, f.sku_id ORDER BY f.forecast_date)
),
projected AS (
    SELECT d.*, s.on_hand_units, nt.next_delivery_date,
           s.on_hand_units + d.cum_inbound - d.cum_forecast AS projected_on_hand
    FROM daily d
    JOIN stock s USING (store_id, sku_id)
    LEFT JOIN next_truck nt USING (store_id)
),
summary AS (
    SELECT store_id, sku_id,
           ANY_VALUE(on_hand_units) AS on_hand_units,
           ANY_VALUE(next_delivery_date) AS next_delivery_date,
           SUM(inbound_units) AS inbound_units_7d,
           SUM(forecast_units) AS forecast_units_7d,
           MIN(CASE WHEN projected_on_hand < 0.5 THEN forecast_date END) AS projected_stockout_date,
           MIN(CASE WHEN projected_on_hand < 0.5 THEN day_n END) AS days_until_stockout,
           MIN(CASE WHEN projected_on_hand < 0.5 AND (forecast_date < next_delivery_date
                                                      OR next_delivery_date IS NULL)
                    THEN day_n END) AS days_until_stockout_before_truck,
           MIN(projected_on_hand) AS min_projected_on_hand
    FROM projected
    GROUP BY ALL
)
SELECT
    sm.store_id, s.store_name, s.city, s.store_format,
    sm.sku_id, p.product_name, p.category,
    sm.on_hand_units,
    sm.inbound_units_7d,
    ROUND(sm.forecast_units_7d, 1) AS forecast_units_7d,
    ROUND(sm.on_hand_units / NULLIF(sm.forecast_units_7d / 7.0, 0), 1) AS days_of_cover,
    sm.projected_stockout_date,
    sm.days_until_stockout,
    CAST(sm.next_delivery_date AS DATE) AS next_delivery_date,
    sm.days_until_stockout_before_truck IS NOT NULL AS runs_out_before_next_delivery,
    ROUND(GREATEST(0, -sm.min_projected_on_hand), 1) AS shortfall_units_7d,
    ROUND(GREATEST(0, -sm.min_projected_on_hand) * p.base_price_inr, 0) AS revenue_at_risk_inr,
    CASE WHEN sm.days_until_stockout_before_truck <= 3 THEN 'high'
         WHEN sm.days_until_stockout_before_truck <= 7 THEN 'medium'
         ELSE 'low' END AS risk_level,
    (SELECT as_of FROM as_of) AS as_of_date
FROM summary sm
JOIN marts.dim_store s USING (store_id)
JOIN marts.dim_product p USING (sku_id);
