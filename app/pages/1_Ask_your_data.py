"""Ask your data: plain-English questions over the marts, through the askdata guardrails."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from askdata import AskData, has_key  # noqa: E402

st.set_page_config(page_title="Ask your data", layout="wide")
st.title("Ask your data")
mode = "Claude (API key found)" if has_key() else "offline rules (no API key needed)"
st.caption(f"Translator: {mode}. Every query is checked before it runs: one read-only SELECT, "
           "allowlisted tables only, row cap and timeout.")


@st.cache_resource
def asker():
    return AskData(ROOT / "evals" / "askdata.yaml", os.environ.get("ASKDATA_TRANSLATOR", "auto"))


examples = ["Which Pune stores stock out first?", "How many SKUs are at high risk in Mumbai?",
            "What is the revenue at risk by city?", "Days of cover for Toned Milk 500ml in Pune stores",
            "Ganesh Chaturthi sales by category"]
cols = st.columns(len(examples))
for c, q in zip(cols, examples):
    if c.button(q, use_container_width=True):
        st.session_state["q"] = q
question = st.text_input("Question", key="q", placeholder="e.g. which Pune stores stock out first?")

if question:
    res = asker().ask(question)
    if res["sql"]:
        st.code(res["sql"], language="sql", wrap_lines=True)
    if res["error"]:
        st.warning(res["error"])
    else:
        import pandas as pd
        st.dataframe(pd.DataFrame(res["rows"], columns=res["columns"]), hide_index=True,
                     use_container_width=True)
        st.caption(f"{len(res['rows'])} rows, {res['elapsed_ms']:.0f} ms, intent: {res['intent']}")
