CREATE OR REPLACE VIEW staging.stg_products AS
SELECT sku_id, product_name, category, CAST(base_price_inr AS DOUBLE) AS base_price_inr, season_tag
FROM raw.products;
