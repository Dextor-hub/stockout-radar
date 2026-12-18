"""Stockout Radar API.

    uvicorn app.api:app --port 8030

Endpoints
    GET  /health
    GET  /forecast?store_id=PUN03&sku_id=SKU004   7-day forecast and stock position for one pair
    GET  /risk?city=Pune&risk_level=high&limit=20  riskiest pairs, filtered
    POST /ask    {"question": "..."}               text-to-SQL over the marts (guarded)
    POST /voice  {"transcript": "..."}             same, but answers in one or two spoken-style sentences
"""
from __future__ import annotations

import os
import threading
from datetime import date
from pathlib import Path

import duckdb
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from askdata import AskData, load_config
from app.voice import spoken_answer

ROOT = Path(__file__).resolve().parents[1]
DB = Path(os.environ.get("STOCKOUT_DB", ROOT / "warehouse" / "stockout.duckdb"))
ASK_CONFIG = ROOT / "evals" / "askdata.yaml"

app = FastAPI(title="Stockout Radar", version="1.0")
_lock = threading.Lock()
_state: dict = {}


def db() -> duckdb.DuckDBPyConnection:
    """One read-only connection for the process, a fresh cursor per request."""
    with _lock:
        if "con" not in _state:
            if not DB.exists():
                raise HTTPException(503, "warehouse not built yet; run python pipeline/run_all.py")
            _state["con"] = duckdb.connect(str(DB), read_only=True)
        return _state["con"].cursor()


def asker() -> AskData:
    with _lock:
        if "ask" not in _state:
            cfg = load_config(ASK_CONFIG, database=str(DB))
            _state["ask"] = AskData(cfg, os.environ.get("ASKDATA_TRANSLATOR", "auto"))
        return _state["ask"]


def rows_as_dicts(cur) -> list[dict]:
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=300)


class VoiceIn(BaseModel):
    transcript: str = Field(min_length=3, max_length=300)


@app.get("/health")
def health():
    cur = db()
    as_of = cur.execute("SELECT MAX(as_of_date) FROM marts.stockout_risk").fetchall()[0][0]
    return {"status": "ok", "as_of_date": str(as_of)}


@app.get("/forecast")
def forecast(store_id: str = Query(..., pattern=r"^[A-Z]{3}\d{2}$"),
             sku_id: str = Query(..., pattern=r"^SKU\d{3}$")):
    cur = db()
    risk = rows_as_dicts(cur.execute(
        "SELECT * FROM marts.stockout_risk WHERE store_id = ? AND sku_id = ?", [store_id, sku_id]))
    if not risk:
        raise HTTPException(404, f"no forecast for {store_id} / {sku_id}")
    daily = rows_as_dicts(cur.execute(
        """SELECT forecast_date, ROUND(forecast_units, 2) AS forecast_units, seasonal_naive_units
           FROM marts.fct_forecast_daily WHERE store_id = ? AND sku_id = ? ORDER BY forecast_date""",
        [store_id, sku_id]))
    r = risk[0]
    return {
        "store_id": store_id, "store_name": r["store_name"], "city": r["city"],
        "sku_id": sku_id, "product_name": r["product_name"],
        "as_of_date": r["as_of_date"], "model_version": "lgbm-v1",
        "daily": daily,
        "forecast_units_7d": r["forecast_units_7d"],
        "on_hand_units": r["on_hand_units"], "inbound_units_7d": r["inbound_units_7d"],
        "days_of_cover": r["days_of_cover"],
        "projected_stockout_date": r["projected_stockout_date"],
        "risk_level": r["risk_level"], "shortfall_units_7d": r["shortfall_units_7d"],
    }


@app.get("/risk")
def risk(city: str | None = None, store_id: str | None = None,
         risk_level: str | None = Query(None, pattern="^(high|medium|low)$"),
         limit: int = Query(20, ge=1, le=200)):
    where, params = ["1 = 1"], []
    for col, val in (("city", city), ("store_id", store_id), ("risk_level", risk_level)):
        if val:
            where.append(f"{col} = ?")
            params.append(val)
    cur = db()
    rows = rows_as_dicts(cur.execute(
        f"""SELECT store_id, store_name, city, sku_id, product_name, on_hand_units, forecast_units_7d,
                   days_of_cover, projected_stockout_date, days_until_stockout, shortfall_units_7d,
                   revenue_at_risk_inr, risk_level
            FROM marts.stockout_risk WHERE {' AND '.join(where)}
            ORDER BY days_until_stockout NULLS LAST, shortfall_units_7d DESC LIMIT ?""",
        params + [limit]))
    return {"count": len(rows), "items": rows}


@app.post("/ask")
def ask(body: AskIn):
    res = asker().ask(body.question)
    res["rows"] = [[str(v) if isinstance(v, date) else v for v in r] for r in res["rows"]]
    return res


@app.post("/voice")
def voice(body: VoiceIn):
    """Stub for a 'call your dashboard' hook: a phone or speech service sends the
    transcript, we send back a sentence it can read out."""
    res = asker().ask(body.transcript)
    return {"answer": spoken_answer(res), "sql": res["sql"], "intent": res["intent"],
            "error": res["error"]}
