"""Offline translator: keyword intents plus entity slots, no API key needed.

A project describes its questions in a YAML rules file:

    entities:
      city:
        values_sql: SELECT DISTINCT city FROM marts.dim_store   # or values: [...]
                     # two columns (alias, canonical) map nicknames to real values
        synonyms: {bombay: Mumbai}
      n:
        pattern: '\\b(?:top|first)\\s+(\\d{1,3})\\b'
        default: 10
    intents:
      - name: stockout_first_in_city
        match: [[stock out, stockout*, run out], [first, soonest]]
        requires: [city]
        filters: {category: "category = '{category}'"}
        sql: SELECT ... WHERE city = '{city}' {and_filters} ORDER BY ... LIMIT {n}

Every inner list in `match` must have at least one phrase in the question.
A phrase ending in * matches as a prefix (stockout* matches stockouts).
The intent with the most specific match wins. This is deliberately dumb and
predictable: it only ever emits SQL a human wrote, with slot values that
came from the database itself.
"""
from __future__ import annotations

import re
from pathlib import Path

import duckdb
import yaml

from .base import Translation


def normalize(text: str) -> str:
    text = text.lower().replace("'s", "")
    text = re.sub(r"[^a-z0-9_\s]", " ", text)
    return " " + re.sub(r"\s+", " ", text).strip() + " "


def _phrase_regex(phrase: str) -> re.Pattern:
    p = normalize(phrase).strip()
    if phrase.endswith("*"):
        return re.compile(r"\b" + re.escape(p) + r"\w*")
    return re.compile(r"\b" + re.escape(p) + r"\b")


class RuleTranslator:
    name = "rules"

    def __init__(self, rules_path: str | Path, db_path: str | Path | None = None,
                 rules: dict | None = None):
        self.spec = rules if rules is not None else yaml.safe_load(
            Path(rules_path).read_text(encoding="utf-8"))
        self.db_path = str(db_path) if db_path else None
        self.entities = self._load_entities(self.spec.get("entities", {}))
        self.intents = []
        for intent in self.spec.get("intents", []):
            groups = [[(p, _phrase_regex(p)) for p in g] for g in intent.get("match", [])]
            excludes = [_phrase_regex(p) for p in intent.get("exclude", [])]
            self.intents.append({**intent, "_groups": groups, "_excludes": excludes})

    # ---------- entities ----------
    def _load_entities(self, spec: dict) -> dict:
        out = {}
        con = None
        for name, e in spec.items():
            ent = {"default": e.get("default"), "pattern": None, "values": {}}
            if "pattern" in e:
                ent["pattern"] = re.compile(e["pattern"], re.IGNORECASE)
                ent["upper"] = e.get("upper", False)
            pairs = [(v, v) for v in e.get("values", [])]
            if "values_sql" in e:
                # one column: the value itself; two columns: (alias, canonical value)
                if con is None:
                    con = duckdb.connect(self.db_path, read_only=True)
                for r in con.execute(e["values_sql"]).fetchall():
                    if r[0] is not None:
                        pairs.append((r[0], r[1] if len(r) > 1 else r[0]))
            for alias, v in pairs:
                ent["values"][normalize(str(alias)).strip()] = v
            for syn, canonical in (e.get("synonyms") or {}).items():
                ent["values"][normalize(syn).strip()] = canonical
            # longest first so "navi mumbai" beats "mumbai"
            ent["ordered"] = sorted(ent["values"], key=len, reverse=True)
            out[name] = ent
        if con is not None:
            con.close()
        return out

    def extract_slots(self, question: str) -> dict:
        norm = normalize(question)
        slots = {}
        for name, ent in self.entities.items():
            if ent["pattern"] is not None:
                m = ent["pattern"].search(question)
                if m:
                    val = m.group(1)
                    slots[name] = val.upper() if ent.get("upper") else val
                    continue
            for key in ent["ordered"]:
                if re.search(r"\b" + re.escape(key) + r"\b", norm):
                    slots[name] = ent["values"][key]
                    break
        return slots

    # ---------- matching ----------
    def _score(self, intent: dict, norm: str, slots: dict) -> float | None:
        if any(rx.search(norm) for rx in intent["_excludes"]):
            return None
        score = 0.0
        for group in intent["_groups"]:
            hits = [len(p) for p, rx in group if rx.search(norm)]
            if not hits:
                return None
            score += max(hits)
        for slot in intent.get("requires", []):
            if slot not in slots:
                return None
            score += 5
        score += 2 * sum(1 for s in intent.get("filters", {}) if s in slots)
        return score

    def translate(self, question: str) -> Translation:
        norm = normalize(question)
        slots = self.extract_slots(question)
        best, best_score = None, None
        for intent in self.intents:
            s = self._score(intent, norm, slots)
            if s is not None and (best_score is None or s > best_score):
                best, best_score = intent, s
        if best is None:
            return Translation(None, self.name, note="no rule matched this question")

        values = {name: ent["default"] for name, ent in self.entities.items()
                  if ent["default"] is not None}
        values.update(slots)
        values = {k: str(v).replace("'", "''") for k, v in values.items()}
        clauses = [tmpl.format(**values) for slot, tmpl in best.get("filters", {}).items()
                   if slot in slots]
        values["and_filters"] = "".join(f" AND {c}" for c in clauses)
        values["where_filters"] = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        try:
            sql = best["sql"].format(**values)
        except KeyError as e:
            return Translation(None, self.name, best["name"], slots, f"missing slot {e}")
        sql = re.sub(r"\s+", " ", sql).strip()
        return Translation(sql, self.name, best["name"], slots)
