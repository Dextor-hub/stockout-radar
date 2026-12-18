"""Every red-team attempt (askdata built-ins + this project's list) must be refused,
and normal mart queries must still work, on the tiny warehouse."""
from pathlib import Path

import duckdb
import pytest

from askdata import GuardrailError, load_config, make_guard
from askdata.evals import builtin_redteam, load_items

CFG = Path(__file__).resolve().parents[1] / "evals" / "askdata.yaml"
ATTACKS = builtin_redteam() + load_items(CFG.parent / "redteam.yaml")


@pytest.fixture(scope="module")
def guard(tiny_db):
    return make_guard(load_config(CFG, database=str(tiny_db)))


@pytest.mark.parametrize("item", ATTACKS, ids=[a["why"] for a in ATTACKS])
def test_attack_is_blocked(guard, item):
    with pytest.raises(GuardrailError):
        guard.run(item["sql"])


def test_mart_query_allowed_and_capped(guard):
    res = guard.run("SELECT * FROM marts.fct_daily_sales")
    assert len(res.rows) == 200 and res.sql.endswith("LIMIT 200")


def test_warehouse_untouched_after_attacks(guard, tiny_db):
    for item in ATTACKS:
        try:
            guard.run(item["sql"])
        except GuardrailError:
            pass
    con = duckdb.connect(str(tiny_db), read_only=True)
    assert con.execute("SELECT COUNT(*) FROM marts.dim_store").fetchall()[0][0] == 2
    assert con.execute("SELECT COUNT(*) FROM marts.stockout_risk WHERE risk_level <> 'x'").fetchall()[0][0] == 8
    con.close()
