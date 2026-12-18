"""Train the 7-day demand model, backtest it, and write next week's forecast.

    python pipeline/train_forecast.py              # backtest + final forecast
    python pipeline/train_forecast.py --skip-backtest

Backtest: rolling origin. For each of the last N weeks we pretend it is the
Sunday before, train only on data up to that day, forecast the next 7 days,
and score against what actually sold. The model is compared with two simple
baselines:
  - seasonal naive: same weekday last week (lag 7)
  - 28-day mean: average daily sales over the 4 weeks before the origin

Days that ended in a stockout are left out of training and scoring. On those
days sales are capped by stock, so they say nothing reliable about demand.

The same backtest also checks the stockout flag itself: at each origin we
project stock forward with the forecast and the trucks already ordered, flag
pairs that would hit zero within 7 days, and compare with whether they
actually did (end-of-day on hand = 0).
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import timedelta
from pathlib import Path

import duckdb
import lightgbm as lgb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "warehouse" / "stockout.duckdb"
MODELS = ROOT / "models"
METRICS = ROOT / "metrics"
MODEL_VERSION = "lgbm-v1"

CATEGORICAL = ["store_id", "sku_id", "city", "store_format", "category"]
NUMERIC = ["discount_pct", "regional_festival", "weekday", "month", "is_weekend", "is_month_start",
           "is_diwali_window", "is_holi_window", "is_eid_window", "is_christmas_window",
           "days_to_diwali", "lag_7", "lag_14", "lag_21", "lag_28", "lag_364", "lag_7_stockout",
           "mean_7", "mean_28", "mean_84", "std_28", "stockout_days_28", "mean_7_last_year"]
FEATURES = CATEGORICAL + NUMERIC
PARAMS = {
    "objective": "tweedie", "tweedie_variance_power": 1.2, "learning_rate": 0.08,
    "num_leaves": 63, "min_data_in_leaf": 100, "feature_fraction": 0.8,
    "bagging_fraction": 0.7, "bagging_freq": 1, "max_bin": 127, "verbose": -1,
    "num_threads": 4, "seed": 7,
}
NUM_ROUNDS = 300
MIN_HISTORY_DAYS = 35   # first weeks have no lag_28 / mean_28
ASSUMED_LEAD_DAYS = 3   # middle of the 2-4 day supplier lead time; picked up front, not tuned


def load_frames(con):
    feats = con.execute("SELECT * FROM marts.ml_demand_features").fetchdf()
    feats["feature_date"] = pd.to_datetime(feats["feature_date"])
    for c in CATEGORICAL:
        feats[c] = feats[c].astype("category")
    inv = con.execute("""SELECT inv_date, store_id, sku_id, on_hand_units, is_proxy_stockout
                         FROM staging.stg_inventory_daily""").fetchdf()
    inv["inv_date"] = pd.to_datetime(inv["inv_date"])
    rep = con.execute("""SELECT store_id, sku_id, order_date, expected_arrival_date, ordered_units
                         FROM staging.stg_replenishment""").fetchdf()
    rep["order_date"] = pd.to_datetime(rep["order_date"])
    rep["expected_arrival_date"] = pd.to_datetime(rep["expected_arrival_date"])
    review = {sid: [int(x) for x in str(days).split(",")] for sid, days in
              con.execute("SELECT store_id, review_days FROM staging.stg_stores").fetchall()}
    return feats, inv, rep, review


def next_delivery(origin, review_days: list[int]):
    """Earliest day a truck ordered at the store's next stock review could arrive."""
    for k in range(1, 8):
        d = origin + timedelta(days=k)
        if d.weekday() in review_days:
            return d + timedelta(days=ASSUMED_LEAD_DAYS)
    return origin + timedelta(days=7 + ASSUMED_LEAD_DAYS)


def train(df: pd.DataFrame) -> lgb.Booster:
    ok = df["units_sold"].notna() & (df["stockout"] == 0)
    first = df["feature_date"].min() + timedelta(days=MIN_HISTORY_DAYS)
    ok &= df["feature_date"] >= first
    d = df.loc[ok]
    ds = lgb.Dataset(d[FEATURES], label=d["units_sold"].astype(float),
                     categorical_feature=CATEGORICAL, free_raw_data=True)
    return lgb.train(PARAMS, ds, num_boost_round=NUM_ROUNDS)


def metrics(y, yhat) -> dict:
    y, yhat = np.asarray(y, float), np.asarray(yhat, float)
    nz = y > 0
    return {
        "wape": float(np.abs(y - yhat).sum() / y.sum()),
        "mape_nonzero": float(np.mean(np.abs(y[nz] - yhat[nz]) / y[nz])),
        "rmse": float(np.sqrt(np.mean((y - yhat) ** 2))),
        "bias": float((yhat.sum() - y.sum()) / y.sum()),
        "n": int(len(y)),
    }


def project_stockouts(test: pd.DataFrame, pred_col: str, origin, inv, rep, review) -> dict:
    """Project stock forward from the origin with the forecast and trucks already ordered.

    Returns two flags per pair:
      cover_only        - projected stock hits zero at any point in the 7 days
      before_next_truck - it hits zero before the store's next regular delivery
                          (next review day + ASSUMED_LEAD_DAYS) could refill it
    """
    start = inv.loc[inv["inv_date"] == origin, ["store_id", "sku_id", "on_hand_units"]]
    open_orders = rep[(rep["order_date"] <= origin) & (rep["expected_arrival_date"] > origin)]
    arrivals = (open_orders.groupby(["store_id", "sku_id", "expected_arrival_date"])["ordered_units"]
                .sum().rename("arriving").reset_index()
                .rename(columns={"expected_arrival_date": "feature_date"}))
    t = test[["store_id", "sku_id", "feature_date", pred_col]].copy()
    t["store_id"] = t["store_id"].astype(str)
    t["sku_id"] = t["sku_id"].astype(str)
    t = t.merge(arrivals, on=["store_id", "sku_id", "feature_date"], how="left").fillna({"arriving": 0})
    t = t.merge(start, on=["store_id", "sku_id"], how="left")
    t = t.sort_values(["store_id", "sku_id", "feature_date"])
    g = t.groupby(["store_id", "sku_id"], sort=False)
    t["projected"] = t["on_hand_units"] + g["arriving"].cumsum() - g[pred_col].cumsum()
    t["short"] = t["projected"] < 0.5
    refill = {sid: next_delivery(origin, days) for sid, days in review.items()}
    t["before_truck"] = t["feature_date"] < t["store_id"].map(refill)
    keys = ["store_id", "sku_id"]
    return {"cover_only": t.groupby(keys)["short"].any(),
            "before_next_truck": (t["short"] & t["before_truck"]).groupby([t[k] for k in keys]).any()}


def flag_scores(pred: pd.Series, actual: pd.Series) -> dict:
    tp = int((pred & actual).sum())
    fp = int((pred & ~actual).sum())
    fn = int((~pred & actual).sum())
    return {"flagged": int(pred.sum()), "actual_stockouts": int(actual.sum()),
            "precision": tp / (tp + fp) if tp + fp else 0.0,
            "recall": tp / (tp + fn) if tp + fn else 0.0}


def backtest(feats, inv, rep, review, n_folds: int) -> dict:
    hist = feats[feats["units_sold"].notna()]
    last = hist["feature_date"].max()
    origins = [last - timedelta(days=7 * k) for k in range(n_folds, 0, -1)]
    folds, all_rows = [], []
    for origin in origins:
        t0 = time.perf_counter()
        model = train(feats[feats["feature_date"] <= origin])
        train_s = time.perf_counter() - t0
        test = feats[(feats["feature_date"] > origin) &
                     (feats["feature_date"] <= origin + timedelta(days=7))].copy()
        test["pred_model"] = np.clip(model.predict(test[FEATURES]), 0, None)
        test["pred_naive"] = test["lag_7"].fillna(0)
        ma = (hist[(hist["feature_date"] > origin - timedelta(days=28)) & (hist["feature_date"] <= origin)]
              .groupby(["store_id", "sku_id"], observed=True)["units_sold"].mean().rename("pred_ma28"))
        test = test.merge(ma.reset_index(), on=["store_id", "sku_id"], how="left")
        scored = test[test["stockout"] == 0]

        actual = (inv[(inv["inv_date"] > origin) & (inv["inv_date"] <= origin + timedelta(days=7))]
                  .groupby(["store_id", "sku_id"])["is_proxy_stockout"].any())
        flags = {}
        for name, col in (("lightgbm", "pred_model"), ("seasonal_naive", "pred_naive")):
            proj = project_stockouts(test, col, origin, inv, rep, review)
            for rule, p in proj.items():
                flags[f"{name}/{rule}"] = flag_scores(p, actual.reindex(p.index).fillna(False).astype(bool))

        week = scored.groupby(["store_id", "sku_id"], observed=True)[
            ["units_sold", "pred_model", "pred_naive", "pred_ma28"]].sum()
        fold = {
            "origin": str(origin.date()),
            "train_seconds": round(train_s, 1),
            "daily": {k: metrics(scored["units_sold"], scored[c])
                      for k, c in (("lightgbm", "pred_model"), ("seasonal_naive", "pred_naive"),
                                   ("mean_28d", "pred_ma28"))},
            "weekly_total_wape": {k: float(np.abs(week["units_sold"] - week[c]).sum() / week["units_sold"].sum())
                                  for k, c in (("lightgbm", "pred_model"), ("seasonal_naive", "pred_naive"),
                                               ("mean_28d", "pred_ma28"))},
            "stockout_flags": flags,
        }
        folds.append(fold)
        all_rows.append(scored[["units_sold", "pred_model", "pred_naive", "pred_ma28"]])
        print(f"fold {fold['origin']}: train {train_s:.0f}s | WAPE lgbm {fold['daily']['lightgbm']['wape']:.3f}"
              f" naive {fold['daily']['seasonal_naive']['wape']:.3f}"
              f" ma28 {fold['daily']['mean_28d']['wape']:.3f}"
              f" | flags cover-only P {flags['lightgbm/cover_only']['precision']:.2f}"
              f" R {flags['lightgbm/cover_only']['recall']:.2f}"
              f", before-next-truck P {flags['lightgbm/before_next_truck']['precision']:.2f}"
              f" R {flags['lightgbm/before_next_truck']['recall']:.2f}")
    allr = pd.concat(all_rows)
    overall = {k: metrics(allr["units_sold"], allr[c]) for k, c in
               (("lightgbm", "pred_model"), ("seasonal_naive", "pred_naive"), ("mean_28d", "pred_ma28"))}

    def pooled(name):
        f = [x["stockout_flags"][name] for x in folds]
        tp = sum(x["precision"] * x["flagged"] for x in f)
        act = sum(x["actual_stockouts"] for x in f)
        flg = sum(x["flagged"] for x in f)
        return {"flagged": flg, "actual_stockouts": act,
                "precision": tp / flg if flg else 0.0, "recall": tp / act if act else 0.0}

    return {"folds": folds, "overall_daily": overall,
            "overall_weekly_total_wape": {k: float(np.mean([f["weekly_total_wape"][k] for f in folds]))
                                          for k in ("lightgbm", "seasonal_naive", "mean_28d")},
            "overall_stockout_flags": {k: pooled(k) for k in folds[0]["stockout_flags"]},
            "assumed_lead_days": ASSUMED_LEAD_DAYS}


def final_forecast(con, feats, models_dir: Path = MODELS) -> dict:
    hist_end = feats.loc[feats["units_sold"].notna(), "feature_date"].max()
    t0 = time.perf_counter()
    model = train(feats)
    train_s = time.perf_counter() - t0
    models_dir.mkdir(exist_ok=True)
    model.save_model(str(models_dir / "lgbm_demand.txt"))
    fut = feats[feats["feature_date"] > hist_end].copy()
    fut["forecast_units"] = np.clip(model.predict(fut[FEATURES]), 0, None).round(2)
    out = pd.DataFrame({
        "forecast_date": fut["feature_date"].dt.date,
        "store_id": fut["store_id"].astype(str),
        "sku_id": fut["sku_id"].astype(str),
        "forecast_units": fut["forecast_units"],
        "seasonal_naive_units": fut["lag_7"].fillna(0).astype(float),
        "as_of_date": hist_end.date(),
        "model_version": MODEL_VERSION,
    })
    con.execute("CREATE SCHEMA IF NOT EXISTS ml")
    con.register("fc", out)
    con.execute("CREATE OR REPLACE TABLE ml.forecast_daily AS SELECT * FROM fc")
    imp = pd.Series(model.feature_importance("gain"), index=FEATURES).sort_values(ascending=False)
    print(f"final model trained in {train_s:.0f}s; forecast rows {len(out):,} "
          f"for {out['forecast_date'].min()} to {out['forecast_date'].max()}")
    return {"train_seconds": round(train_s, 1), "rows": len(out), "as_of": str(hist_end.date()),
            "top_features_by_gain": {k: round(float(v) / imp.sum(), 4) for k, v in imp.head(10).items()}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--folds", type=int, default=6)
    ap.add_argument("--skip-backtest", action="store_true")
    args = ap.parse_args()
    METRICS.mkdir(exist_ok=True)
    con = duckdb.connect(str(DB))
    t0 = time.perf_counter()
    feats, inv, rep, review = load_frames(con)
    print(f"loaded {len(feats):,} feature rows in {time.perf_counter() - t0:.0f}s")
    report = {"model_version": MODEL_VERSION, "params": PARAMS, "num_rounds": NUM_ROUNDS}
    if not args.skip_backtest:
        report["backtest"] = backtest(feats, inv, rep, review, args.folds)
    report["final"] = final_forecast(con, feats)
    con.close()
    path = METRICS / ("backtest.json" if not args.skip_backtest else "final_only.json")
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("wrote", path)


if __name__ == "__main__":
    main()
