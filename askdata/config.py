"""Project config. Paths in the YAML are relative to the YAML file itself.

    database: ../warehouse/app.duckdb
    allowed_tables: [marts.fct_sales, marts.dim_store]
    max_rows: 200
    timeout_s: 5
    rules: rules.yaml
    questions: questions.yaml
    redteam: redteam.yaml          # optional; the built-in list always runs too
    column_notes: {marts.fct_sales.units: "units sold that day"}
    claude_instructions: "Dates are in IST."   # optional extra prompt text
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class AskConfig:
    database: Path
    allowed_tables: list[str]
    max_rows: int = 200
    timeout_s: float = 5.0
    rules: Path | None = None
    questions: Path | None = None
    redteam: Path | None = None
    column_notes: dict = field(default_factory=dict)
    claude_instructions: str = ""


def load_config(path: str | Path, **overrides) -> AskConfig:
    path = Path(path).resolve()
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw.update({k: v for k, v in overrides.items() if v is not None})
    base = path.parent

    def p(key):
        v = raw.get(key)
        if v is None:
            return None
        v = Path(v)
        return v if v.is_absolute() else (base / v).resolve()

    return AskConfig(
        database=p("database"),
        allowed_tables=[t.lower() for t in raw["allowed_tables"]],
        max_rows=int(raw.get("max_rows", 200)),
        timeout_s=float(raw.get("timeout_s", 5)),
        rules=p("rules"),
        questions=p("questions"),
        redteam=p("redteam"),
        column_notes=raw.get("column_notes") or {},
        claude_instructions=raw.get("claude_instructions", ""),
    )
