CREATE OR REPLACE TABLE marts.dim_product AS
SELECT sku_id, product_name, category, base_price_inr
FROM staging.stg_products;
