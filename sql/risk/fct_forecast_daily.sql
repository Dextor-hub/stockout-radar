-- Model output written by pipeline/train_forecast.py, joined to names.
CREATE OR REPLACE VIEW marts.fct_forecast_daily AS
SELECT f.forecast_date, f.store_id, s.store_name, s.city, f.sku_id, p.product_name, p.category,
       f.forecast_units, f.seasonal_naive_units, f.as_of_date, f.model_version
FROM ml.forecast_daily f
JOIN marts.dim_store s USING (store_id)
JOIN marts.dim_product p USING (sku_id);
