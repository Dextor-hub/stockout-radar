import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client(tiny_db):
    import os
    os.environ["STOCKOUT_DB"] = str(tiny_db)
    os.environ["ASKDATA_TRANSLATOR"] = "rules"
    import app.api as api
    importlib.reload(api)
    return TestClient(api.app)


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["as_of_date"] == "2026-12-13"


def test_forecast_pair(client):
    r = client.get("/forecast", params={"store_id": "PUN03", "sku_id": "SKU011"})
    assert r.status_code == 200
    body = r.json()
    assert len(body["daily"]) == 7
    assert abs(sum(d["forecast_units"] for d in body["daily"]) - body["forecast_units_7d"]) < 0.5
    assert body["risk_level"] in ("high", "medium", "low")


def test_forecast_validates_input(client):
    assert client.get("/forecast", params={"store_id": "x'; DROP", "sku_id": "SKU011"}).status_code == 422
    assert client.get("/forecast", params={"store_id": "PUN09", "sku_id": "SKU011"}).status_code == 404


def test_risk_filter(client):
    r = client.get("/risk", params={"city": "Pune", "limit": 5}).json()
    assert r["count"] <= 5 and all(i["city"] == "Pune" for i in r["items"])


def test_ask_runs_guarded_sql(client):
    r = client.post("/ask", json={"question": "Which Pune stores stock out first?"}).json()
    assert r["error"] is None and r["intent"] == "first_stockout_by_store_in_city"
    assert "LIMIT" in r["sql"]


def test_ask_refuses_unknown(client):
    r = client.post("/ask", json={"question": "drop table marts.dim_store please"}).json()
    assert r["error"] is not None and r["rows"] == []


def test_voice_answer(client):
    r = client.post("/voice", json={"transcript": "how many stores are there in each city"}).json()
    assert r["answer"].startswith("Top of the list is Pune")
