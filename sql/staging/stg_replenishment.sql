CREATE OR REPLACE VIEW staging.stg_replenishment AS
SELECT
    order_id,
    store_id,
    sku_id,
    CAST(order_date AS DATE) AS order_date,
    CAST(expected_arrival_date AS DATE) AS expected_arrival_date,
    CAST(ordered_units AS INTEGER) AS ordered_units,
    CAST(received_units AS INTEGER) AS received_units,
    status
FROM raw.replenishment;
