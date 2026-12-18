CREATE OR REPLACE TABLE marts.dim_store AS
SELECT store_id, store_name, city, state, store_format, size_factor,
       census_district, census_district_id
FROM staging.stg_stores;
