"""Glue: question -> translator -> guardrails -> rows."""
from __future__ import annotations

import time
from pathlib import Path

from .config import AskConfig, load_config
from .guardrails import Guard, GuardConfig, GuardrailError
from .schema import describe_schema
from .translators.base import Translation, Translator
from .translators.claude import ClaudeTranslator, has_key
from .translators.rules import RuleTranslator


def make_guard(cfg: AskConfig) -> Guard:
    return Guard(str(cfg.database), GuardConfig(cfg.allowed_tables, cfg.max_rows, cfg.timeout_s))


def get_translator(cfg: AskConfig, prefer: str = "auto") -> Translator:
    """prefer: "rules", "claude" or "auto" (Claude only if a key is set)."""
    if prefer == "claude" or (prefer == "auto" and has_key()):
        schema = describe_schema(str(cfg.database), cfg.allowed_tables, cfg.column_notes)
        return ClaudeTranslator(schema, cfg.claude_instructions)
    if cfg.rules is None:
        raise ValueError("config has no rules file and no ANTHROPIC_API_KEY is set")
    return RuleTranslator(cfg.rules, cfg.database)


class AskData:
    def __init__(self, config: AskConfig | str | Path, translator: str | Translator = "auto"):
        self.cfg = config if isinstance(config, AskConfig) else load_config(config)
        self.guard = make_guard(self.cfg)
        self.translator = (get_translator(self.cfg, translator)
                           if isinstance(translator, str) else translator)

    def ask(self, question: str) -> dict:
        start = time.perf_counter()
        out = {"question": question, "translator": self.translator.name, "sql": None,
               "intent": None, "columns": [], "rows": [], "error": None, "truncated": False}
        try:
            t: Translation = self.translator.translate(question)
        except Exception as e:  # network errors etc. should not crash the app
            out["error"] = f"translator failed: {e}"
            out["elapsed_ms"] = (time.perf_counter() - start) * 1000
            return out
        out["intent"] = t.intent
        if t.sql is None:
            out["error"] = t.note or "could not translate the question"
        else:
            try:
                res = self.guard.run(t.sql)
                out.update(sql=res.sql, columns=res.columns, rows=res.rows, truncated=res.truncated)
            except GuardrailError as e:
                out["sql"] = t.sql
                out["error"] = f"blocked: {e}"
        out["elapsed_ms"] = (time.perf_counter() - start) * 1000
        return out
