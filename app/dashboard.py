"""Stockout Radar dashboard.   streamlit run app/dashboard.py --server.port 8531"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import plotly.graph_objects as go  # noqa: E402
import streamlit as st  # noqa: E402

from app.data import ACTUAL, BASELINE, FORECAST, RISK_COLORS, backtest, query  # noqa: E402

st.set_page_config(page_title="Stockout Radar", layout="wide")
st.title("Stockout Radar")
st.caption("Synthetic Indian retail data: 30 stores, 50 SKUs. Which store x SKU pairs run out in the next 7 days?")

risk = query("SELECT * FROM marts.stockout_risk")
for col in ("as_of_date", "projected_stockout_date", "next_delivery_date"):
    risk[col] = pd.to_datetime(risk[col]).dt.date
risk["inbound_units_7d"] = risk["inbound_units_7d"].fillna(0).astype(int)
as_of = risk["as_of_date"].iloc[0]

f1, f2, f3 = st.columns(3)
cities = sorted(risk["city"].unique())
city = f1.selectbox("City", ["All"] + cities, index=(cities.index("Pune") + 1))
category = f2.selectbox("Category", ["All"] + sorted(risk["category"].unique()))
levels = f3.multiselect("Risk level", ["high", "medium", "low"], default=["high", "medium"])

view = risk.copy()
if city != "All":
    view = view[view["city"] == city]
if category != "All":
    view = view[view["category"] == category]

k1, k2, k3, k4 = st.columns(4)
k1.metric("High risk pairs (stockout within 3 days)", int((view["risk_level"] == "high").sum()))
k2.metric("Medium risk (within 7 days)", int((view["risk_level"] == "medium").sum()))
k3.metric("Revenue at risk next 7 days", f"Rs {view['revenue_at_risk_inr'].sum():,.0f}")
k4.metric("Data as of", str(as_of))

# ---- chart 1: at-risk pairs by store, stacked by risk level ----
c1, c2 = st.columns(2)
by_store = (view[view["risk_level"].isin(["high", "medium"])]
            .groupby(["store_name", "risk_level"]).size().unstack(fill_value=0)
            .reindex(columns=["high", "medium"], fill_value=0))
by_store = by_store.assign(total=by_store.sum(axis=1)).sort_values("total")
fig1 = go.Figure()
for lvl in ["high", "medium"]:
    fig1.add_bar(y=by_store.index, x=by_store[lvl], name=f"{lvl} risk", orientation="h",
                 marker=dict(color=RISK_COLORS[lvl], line=dict(color="white", width=2)),
                 hovertemplate="%{y}<br>" + lvl + " risk: %{x} SKUs<extra></extra>")
fig1.update_layout(barmode="stack", title="SKUs at risk by store", height=420,
                   xaxis_title="SKUs projected to run out", legend=dict(orientation="h", y=-0.15),
                   margin=dict(l=10, r=10, t=50, b=10))
c1.plotly_chart(fig1, use_container_width=True)

# ---- chart 2: history + forecast for one pair ----
pairs = view.sort_values(["days_until_stockout", "shortfall_units_7d"], ascending=[True, False],
                         na_position="last")
labels = (pairs["store_name"] + " | " + pairs["product_name"]).tolist()
choice = c2.selectbox("Store x product", labels, index=0) if labels else None
if choice:
    row = pairs.iloc[labels.index(choice)]
    hist = query("""SELECT sales_date, units_sold, on_hand_units FROM marts.fct_daily_sales
                    WHERE store_id = ? AND sku_id = ? AND sales_date > ?::DATE - INTERVAL 56 DAY
                    ORDER BY sales_date""", (row.store_id, row.sku_id, str(as_of)))
    fc = query("""SELECT forecast_date, forecast_units, seasonal_naive_units FROM marts.fct_forecast_daily
                  WHERE store_id = ? AND sku_id = ? ORDER BY forecast_date""", (row.store_id, row.sku_id))
    fig2 = go.Figure()
    fig2.add_scatter(x=hist["sales_date"], y=hist["units_sold"], name="units sold", mode="lines",
                     line=dict(color=ACTUAL, width=2))
    fig2.add_scatter(x=fc["forecast_date"], y=fc["seasonal_naive_units"], name="same day last week",
                     mode="lines", line=dict(color=BASELINE, width=2, dash="dot"))
    fig2.add_scatter(x=fc["forecast_date"], y=fc["forecast_units"], name="LightGBM forecast",
                     mode="lines+markers", line=dict(color=FORECAST, width=2), marker=dict(size=8))
    fig2.update_layout(title=f"Daily units: last 8 weeks and next 7 days", height=420, hovermode="x unified",
                       yaxis_title="units", legend=dict(orientation="h", y=-0.15),
                       margin=dict(l=10, r=10, t=50, b=10))
    c2.plotly_chart(fig2, use_container_width=True)
    stockout = row.projected_stockout_date
    c2.markdown(
        f"**{row.risk_level.upper()} risk.** On hand {row.on_hand_units} units, "
        f"{row.inbound_units_7d} on the way, forecast {row.forecast_units_7d:.0f} units this week. "
        + (f"Projected to hit zero on **{stockout}**; next regular delivery {row.next_delivery_date}."
           if pd.notna(stockout) else "Covered for 7 days."))

# ---- chart 3: backtest, model vs baselines ----
c3, c4 = st.columns(2)
bt = backtest()
if bt and "backtest" in bt:
    o = bt["backtest"]["overall_daily"]
    names = {"lightgbm": "LightGBM", "seasonal_naive": "Seasonal naive (last week)", "mean_28d": "28-day mean"}
    fig3 = go.Figure()
    fig3.add_bar(x=[names[k] for k in names], y=[o[k]["wape"] * 100 for k in names],
                 marker=dict(color=[FORECAST, BASELINE, BASELINE]),
                 text=[f"{o[k]['wape'] * 100:.1f}%" for k in names], textposition="outside",
                 hovertemplate="%{x}<br>WAPE %{y:.1f}%<extra></extra>")
    fig3.update_layout(title=f"Backtest: daily WAPE over {len(bt['backtest']['folds'])} weekly folds (lower is better)",
                       height=380, yaxis_title="WAPE %", margin=dict(l=10, r=10, t=50, b=10),
                       yaxis=dict(range=[0, max(o[k]["wape"] for k in names) * 100 * 1.2]))
    c3.plotly_chart(fig3, use_container_width=True)

table = view[view["risk_level"].isin(levels)].sort_values(
    ["days_until_stockout", "shortfall_units_7d"], ascending=[True, False], na_position="last")
c4.subheader("Pairs to act on")
c4.dataframe(table[["store_name", "product_name", "risk_level", "on_hand_units", "inbound_units_7d",
                    "forecast_units_7d", "projected_stockout_date", "next_delivery_date"]],
             hide_index=True, height=330, use_container_width=True)
