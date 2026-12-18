CREATE OR REPLACE VIEW staging.stg_regional_festivals AS
SELECT CAST(date AS DATE) AS fest_date, state, festival_name
FROM raw.regional_festivals;
