"""Run the whole pipeline end to end.

    python pipeline/run_all.py               # data, warehouse, backtest, forecast, risk, text-to-SQL eval
    python pipeline/run_all.py --quick       # skip the 6-fold backtest (about 4 minutes on an i3)
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def step(name, args):
    t0 = time.perf_counter()
    print(f"\n=== {name}")
    subprocess.run([PY, *args], cwd=ROOT, check=True)
    print(f"--- {name} took {time.perf_counter() - t0:.0f}s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()
    step("generate synthetic data", ["pipeline/generate_demo_data.py"])
    step("load raw tables", ["pipeline/ingest.py"])
    step("build staging and marts", ["pipeline/build_models.py", "core"])
    step("train, backtest and forecast", ["pipeline/train_forecast.py"] + (["--skip-backtest"] if args.quick else []))
    step("build stockout risk mart", ["pipeline/build_models.py", "risk"])
    step("text-to-SQL eval (25 questions)", ["-m", "askdata", "eval", "--config", "evals/askdata.yaml", "--out", "metrics"])
    step("text-to-SQL eval (10 held-out paraphrases)", ["-m", "askdata", "eval", "--config", "evals/askdata.yaml",
                                                        "--questions", "evals/paraphrases.yaml", "--out", "metrics"])


if __name__ == "__main__":
    main()
