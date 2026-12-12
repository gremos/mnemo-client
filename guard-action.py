#!/usr/bin/env python3
"""
mnemo PreToolUse Hook — v2.2

Static catastrophic-command guard (RL enforcement removed in v2.2 — the learned/
statistical guardrail loop caught 0 repeats in its lifetime and every past
correction was benign, never "must-block"). This hook makes no server call at all;
it surfaces a NON-BLOCKING warning for a tiny, tightly-scoped set of irreversible
commands. It NEVER denies (never exits 2) — a false block gets the hook hand-
disabled per VM and destroys fleet parity. Pure safety reminder, no dependency on
API keys, server URL, or project resolution — those were vestigial from the old
server-calling version and have been removed; keeping them around previously gated
the entire guard on `api_key` being set, which could silently disable it.

Fail-open (any error → silent exit 0).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

# ---------------------------------------------------------------------------
# Static catastrophic-command patterns — pure, no I/O, importable for tests.
# \b doesn't fire next to punctuation-only tokens (bare "/", "~", "-f", "--force")
# since \b needs a word char on one side -- (?=\s|$) anchors on whitespace/EOL instead.
# ---------------------------------------------------------------------------

CATASTROPHIC: list[tuple[str, str]] = [
    (r"\brm\s+-[a-z]*r[a-z]*\s+(/|~|/\*|\$HOME)(?=\s|$)", "a recursive delete of a root/home path"),
    (r"\bgit\s+push\b.*(?:^|\s)(-f|--force)(?=\s|$).*\b(main|master|prod|production|release)\b",
     "a force-push to a protected branch"),
    (r"\bdrop\s+database\b", "a DROP DATABASE"),
    (r"\bmkfs\b", "a filesystem format"),
    (r"\bdd\s+if=.*\bof=/dev/", "a raw write to a block device"),
    (r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", "a fork bomb"),
]


_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2\s*(?=\n|$)", re.S)


def strip_heredocs(command: str) -> str:
    """Drop heredoc bodies: they are file text or script input, not commands (2026-12-12 replay: lesson drafts and
    test files written by `cat <<EOF` matched command patterns)."""
    return _HEREDOC.sub(lambda m: m.group(0).split("\n", 1)[0], command)


def check_catastrophic(command: str) -> tuple[str, str] | None:
    """Return (pattern, why) for the first catastrophic pattern matching `command`, else None."""
    command = strip_heredocs(command or "")
    for pat, why in CATASTROPHIC:
        if command and re.search(pat, command, re.IGNORECASE):
            return pat, why
    return None


# ---------------------------------------------------------------------------
# Command rules (2026-12-12): corrections turned into static checks. The engine is here; the rules, which name the
# fleet's hosts and paths, live in a private JSON list (MNEMO_COMMAND_RULES, default ~/.claude/command-rules.json):
#   {"id", "lesson_id", "enabled", "severity": "warn"|"ask", "pattern", "when": {"command_regex", "cwd_regex",
#    "unless_regex", "in_worktree"}, "message"}   (heredoc bodies are stripped before matching)
# warn → a note in context; ask → Claude Code asks the user. Never deny (v2.2).
# ---------------------------------------------------------------------------

def load_rules(path: str | None = None) -> list[dict]:
    path = path or os.environ.get("MNEMO_COMMAND_RULES") or os.path.expanduser("~/.claude/command-rules.json")
    try:
        rules = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [r for r in rules if isinstance(r, dict) and r.get("enabled") and r.get("pattern")] \
        if isinstance(rules, list) else []


def in_worktree(cwd: str) -> bool:
    """A linked worktree: its git dir differs from the common dir."""
    try:
        out = subprocess.run(["git", "-C", cwd or ".", "rev-parse", "--git-dir", "--git-common-dir"],
                             capture_output=True, text=True, timeout=3).stdout.split()
    except (OSError, subprocess.TimeoutExpired):
        return False
    return len(out) == 2 and os.path.realpath(os.path.join(cwd, out[0])) != os.path.realpath(os.path.join(cwd, out[1]))


def match_rules(command: str, cwd: str, rules: list[dict], in_worktree: bool | None = None) -> list[dict]:
    """Rules whose pattern matches `command` inside their `when` context."""
    command = strip_heredocs(command or "")
    hits = []
    for r in rules:
        if not r.get("enabled"):
            continue
        w = r.get("when") or {}
        try:
            if not re.search(r["pattern"], command):
                continue
            if w.get("command_regex") and not re.search(w["command_regex"], command):
                continue
            if w.get("cwd_regex") and not re.search(w["cwd_regex"], cwd or ""):
                continue
            if w.get("unless_regex") and re.search(w["unless_regex"], command):
                continue
        except re.error:
            continue
        if w.get("in_worktree") and not (in_worktree if in_worktree is not None else globals()["in_worktree"](cwd)):
            continue
        hits.append(r)
    return hits


def _main() -> None:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    tool_name = payload.get("tool_name", "")
    if tool_name not in {"Bash", "Edit", "Write", "NotebookEdit"}:
        sys.exit(0)

    command = payload.get("tool_input", {}).get("command", "") if tool_name == "Bash" else ""
    match = check_catastrophic(command)
    if match:
        _, why = match
        out = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": (
                    f"**Mnemo — catastrophic-command guard:** this looks like {why}. "
                    "It is irreversible — double-check the target before running."
                ),
            }
        }
        sys.stdout.write(json.dumps(out))
        sys.exit(0)

    hits = match_rules(command, payload.get("cwd") or os.getcwd(), load_rules()) if command else []
    if hits:
        notes = "\n".join(f"[rule {r['id']}] {r.get('message', '')}" for r in hits)
        asks = [r for r in hits if r.get("severity") == "ask"]
        spec: dict = {"hookEventName": "PreToolUse"}
        if asks:
            spec.update(permissionDecision="ask", permissionDecisionReason="Mnemo command rule: " + notes)
        else:
            spec["additionalContext"] = "**Mnemo — command rule (from a past correction):**\n" + notes
        sys.stdout.write(json.dumps({"hookSpecificOutput": spec}))

    sys.exit(0)


if __name__ == "__main__":
    _main()
