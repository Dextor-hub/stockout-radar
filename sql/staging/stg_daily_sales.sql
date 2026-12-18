-- One row per store, SKU and day, straight from the POS extract.
CREATE OR REPLACE VIEW staging.stg_daily_sales AS
SELECT
    CAST(date AS DATE) AS sales_date,
    store_id,
    city,
    state,
    sku_id,
    product_name,
    category,
    CAST(units_sold AS INTEGER) AS units_sold,
    CAST(unit_price_inr AS DOUBLE) AS unit_price_inr,
    CAST(on_promo AS BOOLEAN) AS on_promo
FROM raw.sales_daily;
