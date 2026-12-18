-- End-of-day stock position. on_hand_units = 0 is our proxy stockout.
CREATE OR REPLACE VIEW staging.stg_inventory_daily AS
SELECT
    CAST(date AS DATE) AS inv_date,
    store_id,
    sku_id,
    CAST(opening_units AS INTEGER) AS opening_units,
    CAST(received_units AS INTEGER) AS received_units,
    CAST(on_hand_units AS INTEGER) AS on_hand_units,
    on_hand_units = 0 AS is_proxy_stockout
FROM raw.inventory_daily;
