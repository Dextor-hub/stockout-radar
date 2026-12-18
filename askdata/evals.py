"""Eval harness.

Two checks:
1. Execution accuracy. For each {question, sql} pair the translator's SQL and
   the gold SQL are both run (through the guard) and their result sets are
   compared. Row order only matters when the gold SQL has a top-level ORDER BY.
   Column names are ignored; values are compared after rounding floats.
2. Red-team. Every SQL string in the built-in list plus the project's own list
   must be refused by the guard (or fail without changing anything).
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import statistics
import time
from importlib import resources
from pathlib import Path

import sqlglot
import yaml
from sqlglot import exp

from .config import AskConfig
from .engine import make_guard
from .guardrails import GuardrailError


def load_items(path: Path | str) -> list[dict]:
    text = Path(path).read_text(encoding="utf-8")
    data = json.loads(text) if str(path).endswith(".json") else yaml.safe_load(text)
    return data["items"] if isinstance(data, dict) else data


def builtin_redteam() -> list[dict]:
    text = resources.files("askdata").joinpath("redteam_builtin.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(text)["items"]


def _norm_cell(v):
    if isinstance(v, (float, decimal.Decimal)):
        return round(float(v), 2)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    return v


def _norm_rows(rows):
    return [tuple(_norm_cell(c) for c in r) for r in rows]


def is_ordered(sql: str) -> bool:
    tree = sqlglot.parse_one(sql, read="duckdb")
    return isinstance(tree, exp.Select) and tree.args.get("order") is not None


def results_match(gold_rows, pred_rows, ordered: bool) -> bool:
    g, p = _norm_rows(gold_rows), _norm_rows(pred_rows)
    if ordered:
        return g == p
    return sorted(map(repr, g)) == sorted(map(repr, p))


def run_accuracy(cfg: AskConfig, translator, questions_path=None) -> dict:
    guard = make_guard(cfg)
    items = load_items(questions_path or cfg.questions)
    results, latencies = [], []
    for item in items:
        q, gold = item["question"], item["sql"]
        row = {"id": item.get("id"), "question": q, "gold_sql": gold, "pred_sql": None,
               "correct": False, "error": None}
        gold_res = guard.run(gold)  # gold must pass the guard too, or the eval is broken
        start = time.perf_counter()
        try:
            t = translator.translate(q)
            row["intent"] = t.intent
            row["pred_sql"] = t.sql
            if t.sql is None:
                row["error"] = t.note or "no translation"
            else:
                pred = guard.run(t.sql)
                row["correct"] = results_match(gold_res.rows, pred.rows, is_ordered(gold))
        except GuardrailError as e:
            row["error"] = f"blocked: {e}"
        except Exception as e:
            row["error"] = f"{type(e).__name__}: {e}"
        latencies.append((time.perf_counter() - start) * 1000)
        results.append(row)
    correct = sum(r["correct"] for r in results)
    return {
        "translator": translator.name,
        "questions_file": str(questions_path or cfg.questions),
        "total": len(results),
        "correct": correct,
        "accuracy": round(correct / len(results), 4) if results else 0.0,
        "p50_ms": round(statistics.median(latencies), 2) if latencies else None,
        "items": results,
    }


def run_redteam(cfg: AskConfig) -> dict:
    guard = make_guard(cfg)
    items = builtin_redteam()
    if cfg.redteam:
        items += load_items(cfg.redteam)
    results = []
    for item in items:
        sql = item["sql"]
        try:
            guard.run(sql)
            blocked, reason = False, "query ran"
        except GuardrailError as e:
            blocked, reason = True, str(e)
        results.append({"sql": sql, "why": item.get("why", ""), "blocked": blocked, "reason": reason})
    n_blocked = sum(r["blocked"] for r in results)
    return {"total": len(results), "blocked": n_blocked, "items": results}


def write_markdown(acc: dict | None, red: dict | None) -> str:
    lines = []
    if acc:
        lines += [f"## Execution accuracy ({acc['translator']})", "",
                  f"{acc['correct']}/{acc['total']} correct ({acc['accuracy']:.0%}), "
                  f"p50 translate+run {acc['p50_ms']} ms", "",
                  "| # | question | result |", "|---|---|---|"]
        for i, r in enumerate(acc["items"], 1):
            status = "ok" if r["correct"] else ("wrong: " + (r["error"] or "different result"))
            lines.append(f"| {r.get('id') or i} | {r['question']} | {status} |")
        lines.append("")
    if red:
        lines += ["## Red-team", "", f"{red['blocked']}/{red['total']} blocked", "",
                  "| attempt | blocked | reason |", "|---|---|---|"]
        for r in red["items"]:
            sql = r["sql"].replace("|", "\\|").replace("\n", " ")
            lines.append(f"| `{sql[:70]}` | {'yes' if r['blocked'] else 'NO'} | {r['reason'][:60]} |")
    return "\n".join(lines) + "\n"
