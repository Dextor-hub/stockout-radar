"""Optional translator that asks Claude to write the SQL.

Only used when ANTHROPIC_API_KEY is set. The output still goes through the
same guardrails as everything else, so a bad answer gets blocked, not run.
"""
from __future__ import annotations

import os
import re

from .base import Translation

MODEL = "claude-opus-5-5"

PROMPT = """You write DuckDB SQL for a read-only analytics database.
Rules:
- Return exactly one SELECT statement and nothing else. No explanation, no markdown.
- Only use the tables and columns listed below. Always qualify tables with their schema.
- If the question cannot be answered from these tables, return the single word: UNANSWERABLE
{extra}
Schema:
{schema}
"""


def has_key() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


class ClaudeTranslator:
    name = "claude"

    def __init__(self, schema_text: str, extra_instructions: str = "", model: str = MODEL):
        if not has_key():
            raise RuntimeError("ANTHROPIC_API_KEY is not set; use the rules translator instead")
        import anthropic  # imported here so the package works without it installed

        self.client = anthropic.Anthropic()
        self.model = model
        self.system = PROMPT.format(schema=schema_text, extra=extra_instructions)

    def translate(self, question: str) -> Translation:
        # Server-side fallback re-runs a refused request on another model in the same call.
        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=2000,
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=self.system,
            messages=[{"role": "user", "content": question}],
        )
        if response.stop_reason == "refusal":
            return Translation(None, self.name, note="model declined the question")
        text = "".join(b.text for b in response.content if b.type == "text").strip()
        text = re.sub(r"^```(?:sql)?|```$", "", text, flags=re.MULTILINE).strip()
        if not text or text.upper().startswith("UNANSWERABLE"):
            return Translation(None, self.name, note="model said it cannot answer")
        return Translation(text.rstrip(";"), self.name)
