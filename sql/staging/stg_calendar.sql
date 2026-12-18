-- National calendar. Runs past the last sales day so future features exist.
CREATE OR REPLACE VIEW staging.stg_calendar AS
SELECT
    CAST(date AS DATE) AS cal_date,
    CAST(weekday AS INTEGER) AS weekday,
    CAST(is_weekend AS BOOLEAN) AS is_weekend,
    CAST(month AS INTEGER) AS month,
    CAST(is_month_start AS BOOLEAN) AS is_month_start,
    CAST(is_diwali_window AS BOOLEAN) AS is_diwali_window,
    CAST(is_holi_window AS BOOLEAN) AS is_holi_window,
    CAST(is_eid_window AS BOOLEAN) AS is_eid_window,
    CAST(is_christmas_window AS BOOLEAN) AS is_christmas_window,
    CAST(days_to_diwali AS INTEGER) AS days_to_diwali,
    festival_name
FROM raw.calendar;
