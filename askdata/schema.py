"""Describe the allowed tables in plain text, for prompts and for the UI."""
from __future__ import annotations

import duckdb


def describe_schema(db_path: str, allowed_tables: list[str],
                    column_notes: dict[str, str] | None = None,
                    sample_values: int = 6) -> str:
    """Return one block per table: columns, types, and a few example values
    for short text columns. column_notes maps "schema.table.column" to a
    short human description."""
    column_notes = {k.lower(): v for k, v in (column_notes or {}).items()}
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        blocks = []
        for qualified in allowed_tables:
            schema, table = qualified.split(".", 1)
            cols = con.execute(
                """SELECT column_name, data_type FROM information_schema.columns
                   WHERE table_schema = ? AND table_name = ? ORDER BY ordinal_position""",
                [schema, table],
            ).fetchall()
            if not cols:
                continue
            lines = [f"TABLE {qualified}"]
            for name, dtype in cols:
                line = f"  {name} {dtype}"
                note = column_notes.get(f"{qualified}.{name}".lower())
                if note:
                    line += f"  -- {note}"
                if sample_values and dtype.upper() == "VARCHAR":
                    vals = con.execute(
                        f'SELECT DISTINCT "{name}" FROM {schema}."{table}" '
                        f'WHERE "{name}" IS NOT NULL LIMIT {sample_values + 1}'
                    ).fetchall()
                    if len(vals) <= sample_values:
                        line += "  e.g. " + ", ".join(repr(v[0]) for v in vals)
                lines.append(line)
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)
    finally:
        con.close()
