"""Load the raw CSVs (and the CEDA geography master) into DuckDB, schema raw."""
import json
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
REF = ROOT / "data" / "reference"
DB = ROOT / "warehouse" / "stockout.duckdb"

TABLES = ["sales_daily", "inventory_daily", "replenishment", "calendar", "regional_festivals",
          "stores", "products", "promotions"]


def main(db_path: Path = DB, raw_dir: Path = RAW) -> None:
    missing = [t for t in TABLES if not (raw_dir / f"{t}.csv").exists()]
    if missing:
        raise FileNotFoundError(f"Missing {missing}. First run: python pipeline/generate_demo_data.py")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    for table in TABLES:
        path = (raw_dir / f"{table}.csv").as_posix().replace("'", "''")
        con.execute(f"""
            CREATE OR REPLACE TABLE raw.{table} AS
            SELECT * FROM read_csv_auto('{path}', header=true, sample_size=-1)
        """)
        count = con.execute(f"SELECT COUNT(*) FROM raw.{table}").fetchall()[0][0]
        print(f"Loaded raw.{table}: {count:,} rows")

    # CEDA (Ashoka University) census geography master, pulled earlier with
    # pipeline/extractors/inspect_ceda_api.py. Used to tag stores with real
    # census district ids. No token is needed here, the JSON is already saved.
    geo_file = REF / "ceda_geography_master.json"
    if geo_file.exists():
        geo = pd.DataFrame(json.loads(geo_file.read_text(encoding="utf-8"))["output"]["data"])
        con.register("geo_df", geo)
        con.execute("CREATE OR REPLACE TABLE raw.ref_census_districts AS SELECT * FROM geo_df")
        print(f"Loaded raw.ref_census_districts: {len(geo):,} rows")

    print("\nDatabase:", db_path)
    print(con.execute("""
        SELECT MIN(date) AS first_day, MAX(date) AS last_day, COUNT(*) AS rows,
               COUNT(DISTINCT store_id) AS stores, COUNT(DISTINCT sku_id) AS skus
        FROM raw.sales_daily
    """).fetchdf().to_string(index=False))
    con.close()


if __name__ == "__main__":
    main()
