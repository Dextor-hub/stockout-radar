"""Turn a query result into one or two sentences that sound fine read aloud."""
from __future__ import annotations

from datetime import date, datetime


def _say(v) -> str:
    if isinstance(v, (date, datetime)):
        return v.strftime("%A %d %B").replace(" 0", " ")
    if isinstance(v, float):
        return f"{v:,.0f}" if abs(v) >= 100 else f"{v:.1f}".rstrip("0").rstrip(".")
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)


def spoken_answer(res: dict) -> str:
    if res.get("error"):
        if (res["error"] or "").startswith("blocked"):
            return "Sorry, I can't run that kind of request."
        return "Sorry, I didn't catch a question I can answer. Try asking which stores will run out first."
    rows, cols = res["rows"], res["columns"]
    if not rows:
        return "Nothing matched that. Good news if you were asking about stockouts."
    if res.get("intent") == "first_stockout_by_store_in_city":
        first = rows[0]
        text = (f"{first[0]} runs out first, from {_say(first[1])}, with {_say(first[2])} "
                f"products projected to hit zero this week.")
        if len(rows) > 1:
            text += f" Next is {rows[1][0]}, from {_say(rows[1][1])}."
        return text
    if len(rows) == 1 and len(cols) == 1:
        return f"The answer is {_say(rows[0][0])}."
    top = rows[0]
    parts = ", ".join(f"{c.replace('_', ' ')} {_say(v)}" for c, v in zip(cols[1:], top[1:]))
    text = f"Top of the list is {_say(top[0])}" + (f", {parts}." if parts else ".")
    if len(rows) > 1:
        text += f" There are {len(rows) - 1} more on screen."
    return text
