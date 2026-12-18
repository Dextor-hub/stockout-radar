-- The main fact table: sales, stock and calendar context per store, SKU and day.
CREATE OR REPLACE TABLE marts.fct_daily_sales AS
SELECT
    s.sales_date,
    s.store_id,
    st.store_name,
    s.city,
    s.state,
    s.sku_id,
    s.product_name,
    s.category,
    s.units_sold,
    s.unit_price_inr,
    s.units_sold * s.unit_price_inr AS revenue_inr,
    s.on_promo,
    COALESCE(i.on_hand_units, 0) AS on_hand_units,
    COALESCE(i.is_proxy_stockout, FALSE) AS is_proxy_stockout,
    c.is_weekend,
    c.is_diwali_window,
    c.is_holi_window,
    rf.festival_name AS regional_festival
FROM staging.stg_daily_sales s
JOIN staging.stg_stores st USING (store_id)
LEFT JOIN staging.stg_inventory_daily i
  ON i.inv_date = s.sales_date AND i.store_id = s.store_id AND i.sku_id = s.sku_id
LEFT JOIN staging.stg_calendar c
  ON c.cal_date = s.sales_date
LEFT JOIN staging.stg_regional_festivals rf
  ON rf.fest_date = s.sales_date AND rf.state = s.state;
