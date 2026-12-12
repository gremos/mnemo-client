#!/usr/bin/env python3
"""Replay command rules over past Bash calls before shipping them (council 2026-12-12: ≥95% of matches real).

Classifies only — never executes a command. Run it where the transcripts live; it prints per rule the matches (inside
the rule's `when` context), the exposure (pattern matched anywhere) and up to --samples matches to judge.

  scripts/replay_rules.py RULES.json [--glob '~/.claude/projects/*/*.jsonl'] [--exclude SESSION,...] [--samples 10]
"""
from __future__ import annotations

import argparse
import glob
import importlib.util
import json
import os
import re
from collections import defaultdict
from pathlib import Path

_spec = importlib.util.spec_from_file_location("guard", Path(__file__).resolve().parents[1] / "guard-action.py")
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)


def bash_calls(path: str):
    """(session, cwd, command) for every Bash tool call in one transcript."""
    for line in open(path, errors="replace"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") != "assistant":
            continue
        for b in (e.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Bash":
                yield e.get("sessionId", ""), e.get("cwd", ""), str((b.get("input") or {}).get("command", ""))


def replay(rules: list[dict], files: list[str], exclude: set[str]) -> dict:
    out: dict = defaultdict(lambda: {"matches": [], "exposure": 0})
    calls = 0
    for f in files:
        for session, cwd, cmd in bash_calls(f):
            if session in exclude:
                continue
            calls += 1
            wt = "/worktrees/" in cwd or "/.worklog-close/" in cwd      # history: the worktree may be gone
            for r in rules:
                try:
                    if re.search(r["pattern"], cmd):
                        out[r["id"]]["exposure"] += 1
                except re.error:
                    continue
            for r in guard.match_rules(cmd, cwd, rules, worktree=wt):
                m = re.search(r["pattern"], guard.strip_heredocs(cmd), re.M)      # show the matched span, for judging
                span = cmd if not m else "…" + guard.strip_heredocs(cmd)[max(0, m.start() - 60):m.end() + 40] + "…"
                out[r["id"]]["matches"].append((session[:8], span))
    return {"calls": calls, "rules": dict(out)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("rules")
    ap.add_argument("--glob", action="append", default=None)
    ap.add_argument("--exclude", default="")
    ap.add_argument("--samples", type=int, default=10)
    a = ap.parse_args()
    rules = [r for r in json.load(open(a.rules)) if r.get("enabled")]
    files = [f for g in (a.glob or ["~/.claude/projects/*/*.jsonl"]) for f in glob.glob(os.path.expanduser(g))]
    res = replay(rules, files, {x for x in a.exclude.split(",") if x})
    print(f"bash calls replayed: {res['calls']} in {len(files)} transcripts")
    for r in rules:
        x = res["rules"].get(r["id"], {"matches": [], "exposure": 0})
        print(f"\n[{r['id']}] matches {len(x['matches'])}  exposure {x['exposure']}")
        for s, cmd in x["matches"][:a.samples]:
            print(f"  {s}  {' '.join(cmd.split())[:220]}")


if __name__ == "__main__":
    main()
