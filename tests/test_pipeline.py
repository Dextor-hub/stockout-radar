from datetime import date

import numpy as np
import pandas as pd

from conftest import SKUS, STORES


def one(con, sql, params=()):
    return con.execute(sql, list(params)).fetchall()[0][0]


def test_calendar_has_festivals():
    import generate_demo_data as g
    days = g.daterange(date(2026, 10, 25), date(2026, 11, 12))
    cal = g.build_calendar(days).set_index("date")
    assert cal.loc[date(2026, 11, 8), "is_diwali_window"]
    assert cal.loc[date(2026, 11, 8), "festival_name"] == "Diwali"
    assert not cal.loc[date(2026, 11, 12), "is_diwali_window"]
    assert cal.loc[date(2026, 11, 1), "days_to_diwali"] == 7


def test_panel_is_complete(tiny_con):
    n_days = one(tiny_con, "SELECT COUNT(DISTINCT sales_date) FROM marts.fct_daily_sales")
    assert n_days == 728
    assert one(tiny_con, "SELECT COUNT(*) FROM marts.fct_daily_sales") == n_days * len(STORES) * len(SKUS)


def test_inventory_balances(tiny_con):
    bad = one(tiny_con, """SELECT COUNT(*) FROM staging.stg_inventory_daily i
                           JOIN staging.stg_daily_sales s
                             ON s.sales_date = i.inv_date AND s.store_id = i.store_id AND s.sku_id = i.sku_id
                           WHERE i.opening_units + i.received_units - s.units_sold <> i.on_hand_units
                              OR s.units_sold > i.opening_units + i.received_units
                              OR i.on_hand_units < 0""")
    assert bad == 0


def test_proxy_stockout_means_zero_stock(tiny_con):
    assert one(tiny_con, """SELECT COUNT(*) FROM marts.fct_daily_sales
                            WHERE is_proxy_stockout <> (on_hand_units = 0)""") == 0
    assert one(tiny_con, "SELECT SUM(CAST(is_proxy_stockout AS INT)) FROM marts.fct_daily_sales") > 0


def test_stores_get_census_district(tiny_con):
    assert one(tiny_con, "SELECT COUNT(*) FROM marts.dim_store WHERE census_district_id IS NULL") == 0
    assert one(tiny_con, "SELECT census_district_id FROM marts.dim_store WHERE store_id = 'PUN01'") == 521


def test_features_only_look_back_7_days_or_more(tiny_con):
    df = tiny_con.execute("""SELECT feature_date, units_sold, lag_7, mean_7 FROM marts.ml_demand_features
                             WHERE store_id = 'PUN01' AND sku_id = 'SKU011' ORDER BY feature_date""").fetchdf()
    y = df["units_sold"]
    i = 400
    assert df.loc[i, "lag_7"] == y[i - 7]
    assert abs(df.loc[i, "mean_7"] - y[i - 13:i - 6].mean()) < 1e-9
    # the 7 future rows have no target but do have lag features
    fut = df[df["units_sold"].isna()]
    assert len(fut) == 7 and fut["lag_7"].notna().all() and fut["mean_7"].notna().all()


def test_forecast_rows(tiny_con):
    fc = tiny_con.execute("SELECT * FROM ml.forecast_daily").fetchdf()
    assert len(fc) == 7 * len(STORES) * len(SKUS)
    assert (fc["forecast_units"] >= 0).all()
    assert fc["forecast_date"].min() > fc["as_of_date"].max()


def test_risk_matches_manual_projection(tiny_con):
    """Recompute the SQL risk mart in pandas, using the same next-delivery rule as the backtest."""
    import train_forecast as t
    risk = tiny_con.execute("SELECT * FROM marts.stockout_risk").fetchdf()
    assert len(risk) == len(STORES) * len(SKUS)
    as_of = pd.Timestamp(risk["as_of_date"].iloc[0])
    review = {sid: [int(x) for x in str(d).split(",")] for sid, d in
              tiny_con.execute("SELECT store_id, review_days FROM staging.stg_stores").fetchall()}
    for r in risk.itertuples():
        truck = t.next_delivery(as_of, review[r.store_id])
        assert pd.Timestamp(r.next_delivery_date) == truck
        fc = tiny_con.execute("""SELECT forecast_date, forecast_units FROM ml.forecast_daily
                                 WHERE store_id = ? AND sku_id = ? ORDER BY forecast_date""",
                              [r.store_id, r.sku_id]).fetchdf()
        on_hand = one(tiny_con, """SELECT on_hand_units FROM staging.stg_inventory_daily
                                   WHERE store_id = ? AND sku_id = ? AND inv_date = ?""",
                      (r.store_id, r.sku_id, as_of.date()))
        inbound = tiny_con.execute("""SELECT expected_arrival_date, SUM(ordered_units) u FROM staging.stg_replenishment
                                      WHERE store_id = ? AND sku_id = ? AND order_date <= ?
                                        AND expected_arrival_date > ? GROUP BY 1""",
                                   [r.store_id, r.sku_id, as_of.date(), as_of.date()]).fetchdf()
        arr = fc["forecast_date"].map(dict(zip(inbound["expected_arrival_date"], inbound["u"]))).fillna(0)
        projected = (on_hand + arr.cumsum() - fc["forecast_units"].cumsum()).to_numpy()
        before_truck = (pd.to_datetime(fc["forecast_date"]) < truck).to_numpy()
        hit = np.nonzero((projected < 0.5) & before_truck)[0]
        day = int(hit[0]) + 1 if len(hit) else None
        assert bool(r.runs_out_before_next_delivery) == (day is not None), (r.store_id, r.sku_id)
        level = "high" if day is not None and day <= 3 else "medium" if day is not None else "low"
        assert r.risk_level == level


def test_metrics_and_flag_scores():
    import train_forecast as t
    m = t.metrics([10, 0, 5], [8, 1, 5])
    assert abs(m["wape"] - 3 / 15) < 1e-9
    assert abs(m["mape_nonzero"] - 0.1) < 1e-9
    s = t.flag_scores(pd.Series([True, True, False, False]), pd.Series([True, False, True, False]))
    assert s["precision"] == 0.5 and s["recall"] == 0.5


def test_backtest_beats_naive_on_tiny_data(tiny_db):
    """One fold on the tiny warehouse: the model should beat last-week naive on WAPE."""
    import duckdb
    import train_forecast as t
    con = duckdb.connect(str(tiny_db), read_only=True)
    feats, inv, rep, review = t.load_frames(con)
    con.close()
    res = t.backtest(feats, inv, rep, review, n_folds=1)
    o = res["overall_daily"]
    assert o["lightgbm"]["wape"] < o["seasonal_naive"]["wape"]
