#!/usr/bin/env python3
"""wiki-topic.py — UserPromptSubmit: report wiki map changes since the session's map, and point at the wiki page
(team, or Personal in Personal projects) when a prompt names its subject.

Map changes: both map arms (wiki_ab.map_changes, once per index change).
Pointers: arm map_topic only (wiki_ab.arm). Uses the wiki map cached by the session brief (load-context.py), so it
makes no server call; each page is pointed at once per session, at most 2 per prompt. Fails silent.
"""
from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brief_ab  # noqa: E402
import wiki_ab  # noqa: E402
from headless import is_headless, is_machine_prompt  # noqa: E402

if is_headless():                               # claude -p: nobody reads the pointer
    sys.exit(0)

try:
    payload = json.load(sys.stdin)
except Exception:
    sys.exit(0)
session = payload.get("session_id", "")
arm = wiki_ab.arm(session)
if not session or arm == "control":
    sys.exit(0)
prompt = payload.get("prompt", "")
# Only prompts a human typed: subagent hand-backs and task notifications fired 47 of 75 pointers on 101, and 1 of
# their 50 pages was read (2026-10-15); hand-backs matched in their transcript form kept firing (230 of 405, 2026-12-05).
if is_machine_prompt(prompt):
    sys.exit(0)
# Pasted blocks are someone else's text, not the prompt's subject (101, 14 days to 2026-12-05: 20 of 124 pointers, 1 of 41 reads).
prompt = re.sub(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>", " ", prompt, flags=re.S)
changes = wiki_ab.map_changes(session)          # before the match: it refreshes the page cache with new pages


def emit(text: str) -> None:
    if text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                 "additionalContext": brief_ab.cap_text(text)}}))
    sys.exit(0)


if arm != "map_topic":
    emit(changes)
pages = wiki_ab.load_cache(wiki_ab.root_for(payload.get("cwd", "")))
hits = wiki_ab.topic_matches(prompt, pages)
if not hits:
    emit(changes)
state = wiki_ab.CACHE.parent / "wiki-topic" / f"{session}.json"
try:
    done = {i for i in json.loads(state.read_text()) if isinstance(i, str)}
except (OSError, ValueError, TypeError):           # missing or corrupt: point again rather than crash
    done = set()
new = [p for p in hits if p["id"] not in done]
if not new:
    emit(changes)
try:
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps(sorted(done | {p["id"] for p in new})))
except OSError:
    pass
emit("\n".join(t for t in (wiki_ab.pointer_text(new), changes) if t))   # pointer first: a cut only trims the delta
