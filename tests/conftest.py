"""Builds a tiny warehouse (2 Pune stores x 4 SKUs, full 2-year calendar) once per test run."""
import sys
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pipeline"))

STORES = ["PUN01", "PUN03"]
SKUS = ["SKU004", "SKU011", "SKU024", "SKU029"]


@pytest.fixture(scope="session")
def tiny_db(tmp_path_factory):
    import build_models
    import generate_demo_data
    import ingest
    import train_forecast

    root = tmp_path_factory.mktemp("tiny")
    raw = root / "raw"
    db = root / "tiny.duckdb"
    generate_demo_data.main(raw, STORES, SKUS)
    ingest.main(db, raw)
    build_models.run("core", db)
    con = duckdb.connect(str(db))
    feats, _, _, _ = train_forecast.load_frames(con)
    train_forecast.final_forecast(con, feats, models_dir=root / "models")
    con.close()
    build_models.run("risk", db)
    return db


@pytest.fixture()
def tiny_con(tiny_db):
    con = duckdb.connect(str(tiny_db), read_only=True)
    yield con
    con.close()
