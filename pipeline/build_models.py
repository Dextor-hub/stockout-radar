"""Build the staging views and mart tables from the SQL files, in order.

    python pipeline/build_models.py          # staging + marts (before training)
    python pipeline/build_models.py risk     # forecast view + stockout_risk (after training)
"""
import sys
import time
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "warehouse" / "stockout.duckdb"
SQL = ROOT / "sql"

CORE = [
    "staging/stg_daily_sales.sql",
    "staging/stg_inventory_daily.sql",
    "staging/stg_replenishment.sql",
    "staging/stg_calendar.sql",
    "staging/stg_regional_festivals.sql",
    "staging/stg_promotions.sql",
    "staging/stg_stores.sql",
    "staging/stg_products.sql",
    "marts/dim_store.sql",
    "marts/dim_product.sql",
    "marts/fct_daily_sales.sql",
    "marts/ml_demand_features.sql",
]
RISK = ["risk/fct_forecast_daily.sql", "risk/stockout_risk.sql"]


def run(stage: str = "core", db_path: Path = DB) -> None:
    con = duckdb.connect(str(db_path))
    for schema in ("staging", "marts", "ml"):
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
    for rel in CORE if stage == "core" else RISK:
        t0 = time.perf_counter()
        con.execute((SQL / rel).read_text(encoding="utf-8"))
        print(f"built {rel:40s} {time.perf_counter() - t0:6.1f}s")
    if stage == "core":
        print(con.execute("""
            SELECT city, COUNT(DISTINCT store_id) AS stores, SUM(units_sold) AS units,
                   ROUND(SUM(revenue_inr) / 1e7, 2) AS revenue_cr_inr,
                   ROUND(AVG(CAST(is_proxy_stockout AS INT)) * 100, 2) AS stockout_day_pct
            FROM marts.fct_daily_sales GROUP BY 1 ORDER BY revenue_cr_inr DESC
        """).fetchdf().to_string(index=False))
    else:
        print(con.execute("""
            SELECT risk_level, COUNT(*) AS pairs FROM marts.stockout_risk GROUP BY 1 ORDER BY 1
        """).fetchdf().to_string(index=False))
    con.close()


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "core")
