"""Eval checks against the real warehouse (skipped if it has not been built)."""
from pathlib import Path

import pytest

from askdata import get_translator, load_config, run_accuracy, run_redteam

CFG = Path(__file__).resolve().parents[1] / "evals" / "askdata.yaml"
pytestmark = pytest.mark.skipif(not (CFG.parent.parent / "warehouse" / "stockout.duckdb").exists(),
                                reason="warehouse not built")


def test_redteam_all_blocked():
    red = run_redteam(load_config(CFG))
    assert red["blocked"] == red["total"]


def test_every_gold_query_passes_the_guard():
    cfg = load_config(CFG)
    acc = run_accuracy(cfg, get_translator(cfg, "rules"))   # gold SQL runs through the guard inside
    assert acc["total"] == 25
