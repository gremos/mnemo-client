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

import bisect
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


MAX_SCAN = 65536        # longer commands are cut before any regex runs: a hook must never stall a Bash call
_HEREDOC_START = re.compile(r"<<-?\s*(['\"]?)(\w+)\1")
# A heredoc body is text, not a command, only when written to a file or fed to a non-shell interpreter; bodies fed
# to bash/sh/ssh/psql/mysql... are commands and stay (review 2026-12-12).
_TEXT_CONSUMER = re.compile(r"\b(cat|tee|python3?|node|ruby|perl)\b[^|;&<]*$")


def strip_heredocs(command: str) -> str:
    """Drop heredoc bodies that are file text or non-shell code, line by line in linear time (2026-12-12 replay:
    lesson drafts and test files written by `cat <<EOF` matched command patterns). An unterminated heredoc keeps
    its body."""
    lines, out, i = command[:MAX_SCAN].split("\n"), [], 0
    where: dict[str, list[int]] = {}
    for k, line in enumerate(lines):                       # terminator lines, indexed once: linear overall
        where.setdefault(line.strip(), []).append(k)
    while i < len(lines):
        line = lines[i]
        out.append(line)
        m = _HEREDOC_START.search(line)
        if m and _TEXT_CONSUMER.search(line[:m.start()]):
            ks = where.get(m.group(2), [])
            j = bisect.bisect_right(ks, i)
            end = ks[j] if j < len(ks) else None
            if end is not None:
                i = end + 1
                continue
        i += 1
    return "\n".join(out)


def check_catastrophic(command: str) -> tuple[str, str] | None:
    """Return (pattern, why) for the first catastrophic pattern matching `command`, else None."""
    command = (command or "")[:MAX_SCAN]          # raw text: a heredoc fed to a shell may hold the danger
    for pat, why in CATASTROPHIC:
        if command and re.search(pat, command, re.IGNORECASE):
            return pat, why
    return None


# ---------------------------------------------------------------------------
# Command rules (2026-12-12): corrections turned into static checks. The engine is here; the rules, which name the
# fleet's hosts and paths, live in a private JSON list (MNEMO_COMMAND_RULES, default ~/.claude/command-rules.json):
#   {"id", "lesson_id", "enabled", "severity": "warn"|"ask", "pattern", "when": {"command_regex", "cwd_regex",
#    "unless_regex", "in_worktree"}, "message"}   (heredoc bodies are stripped before matching)
# warn → a note in context; ask → Claude Code asks the user. Never deny (v2.2). Headless runs have nobody to ask,
# so `ask` stops the command there (tested 2026-12-12): reserve it for destructive rules with ~0 replayed matches.
# ---------------------------------------------------------------------------

def load_rules(path: str | None = None) -> list[dict]:
    path = path or os.environ.get("MNEMO_COMMAND_RULES") or os.path.expanduser("~/.claude/command-rules.json")
    try:
        rules = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(rules, list):
        return []
    return [r for r in rules if isinstance(r, dict) and r.get("enabled") is True and isinstance(r.get("pattern"), str)
            and isinstance(r.get("when", {}), dict) and isinstance(r.get("id"), str)
            and r.get("severity", "warn") in ("warn", "ask")]


def in_worktree(cwd: str) -> bool:
    """A linked worktree: its git dir differs from the common dir."""
    try:
        out = subprocess.run(["git", "-C", cwd or ".", "rev-parse", "--git-dir", "--git-common-dir"],
                             capture_output=True, text=True, timeout=3).stdout.split()
    except (OSError, subprocess.TimeoutExpired):
        return False
    return len(out) == 2 and os.path.realpath(os.path.join(cwd, out[0])) != os.path.realpath(os.path.join(cwd, out[1]))


def match_rules(command: str, cwd: str, rules: list[dict], worktree: bool | None = None) -> list[dict]:
    """Rules whose pattern matches `command` inside their `when` context."""
    command = strip_heredocs(command or "")
    hits = []
    for r in rules:
        if not isinstance(r, dict) or not r.get("enabled"):
            continue
        w = r.get("when") or {}
        try:
            if not re.search(r["pattern"], command, re.M):
                continue
            if w.get("command_regex") and not re.search(w["command_regex"], command):
                continue
            if w.get("cwd_regex") and not re.search(w["cwd_regex"], cwd or ""):
                continue
            if w.get("unless_regex") and re.search(w["unless_regex"], command):
                continue
        except (re.error, TypeError, AttributeError, KeyError):
            continue
        if w.get("in_worktree"):
            if worktree is None:
                worktree = in_worktree(cwd)            # one git call per Bash command, only when a rule needs it
            if not worktree:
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
    try:
        _main()
    except SystemExit:
        raise
    except Exception:                       # fail-open: a broken rule or payload never breaks a Bash call
        sys.exit(0)
