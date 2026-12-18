"""Shared read-only data access for the dashboard pages."""
import json
from pathlib import Path

import duckdb
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "warehouse" / "stockout.duckdb"
METRICS = ROOT / "metrics" / "backtest.json"

# Status colours for risk (high = critical red, medium = serious orange). Always shown with a text label.
RISK_COLORS = {"high": "#dc3c3d", "medium": "#f18a59", "low": "#0aac23"}
ACTUAL = "#257de0"      # categorical slot 1
FORECAST = "#f47230"    # categorical slot 2
BASELINE = "#8c8c8c"


@st.cache_resource
def con():
    return duckdb.connect(str(DB), read_only=True)


@st.cache_data(ttl=600)
def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    return con().cursor().execute(sql, list(params)).fetchdf()


@st.cache_data
def backtest() -> dict | None:
    return json.loads(METRICS.read_text(encoding="utf-8")) if METRICS.exists() else None
