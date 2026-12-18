CREATE OR REPLACE VIEW staging.stg_stores AS
SELECT
    s.store_id, s.store_name, s.city, s.state, s.store_format,
    CAST(s.size_factor AS DOUBLE) AS size_factor,
    CAST(s.safety_days AS INTEGER) AS safety_days,
    s.review_days,
    s.census_district,
    g.census_district_id,
    g.census_state_id
FROM raw.stores s
LEFT JOIN raw.ref_census_districts g
  ON g.census_district_name = s.census_district
 AND g.census_state_name = s.state;
