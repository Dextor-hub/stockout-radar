-- Planned promotions, known ahead of time (so they are fair forecast inputs).
CREATE OR REPLACE VIEW staging.stg_promotions AS
SELECT promo_id, city, sku_id,
       CAST(start_date AS DATE) AS start_date,
       CAST(end_date AS DATE) AS end_date,
       CAST(discount_pct AS DOUBLE) AS discount_pct
FROM raw.promotions;
