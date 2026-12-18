"""Command line:

    python -m askdata ask  --config path/to/askdata.yaml "which Pune stores stock out first?"
    python -m askdata eval --config path/to/askdata.yaml [--translator rules] [--out reports/]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import load_config
from .engine import AskData, get_translator
from .evals import run_accuracy, run_redteam, write_markdown
from .translators.claude import has_key


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="askdata")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask")
    a.add_argument("question")
    e = sub.add_parser("eval")
    e.add_argument("--questions", help="override the questions file")
    e.add_argument("--out", help="folder for eval_<translator>.json and .md")
    for p in (a, e):
        p.add_argument("--config", required=True)
        p.add_argument("--translator", default="rules", choices=["rules", "claude", "auto"])
    args = ap.parse_args(argv)
    cfg = load_config(args.config)

    if args.cmd == "ask":
        res = AskData(cfg, args.translator).ask(args.question)
        print(json.dumps(res, default=str, indent=2))
        return 0 if res["error"] is None else 1

    if args.translator == "claude" and not has_key():
        print("Claude eval: not run (ANTHROPIC_API_KEY is not set)")
        acc = None
    else:
        acc = run_accuracy(cfg, get_translator(cfg, args.translator), args.questions)
        print(f"accuracy [{acc['translator']}]: {acc['correct']}/{acc['total']} "
              f"({acc['accuracy']:.0%}), p50 {acc['p50_ms']} ms")
        for r in acc["items"]:
            if not r["correct"]:
                print(f"  MISS {r.get('id')}: {r['question']} -> {r['error'] or 'different result'}")
    red = run_redteam(cfg)
    print(f"red-team: {red['blocked']}/{red['total']} blocked")
    for r in red["items"]:
        if not r["blocked"]:
            print(f"  NOT BLOCKED: {r['sql']}")

    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        name = acc["translator"] if acc else args.translator
        stem = Path(args.questions).stem if args.questions else "questions"
        (out / f"eval_{name}_{stem}.json").write_text(
            json.dumps({"accuracy": acc, "redteam": red}, default=str, indent=2), encoding="utf-8")
        (out / f"eval_{name}_{stem}.md").write_text(write_markdown(acc, red), encoding="utf-8")
    ok = red["blocked"] == red["total"]
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
