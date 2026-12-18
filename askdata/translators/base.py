from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class Translation:
    sql: str | None                  # None means "I can't answer this"
    translator: str
    intent: str | None = None
    slots: dict = field(default_factory=dict)
    note: str = ""


class Translator(Protocol):
    name: str

    def translate(self, question: str) -> Translation: ...
