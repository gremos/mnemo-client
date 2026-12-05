#!/usr/bin/env python3
"""wiki-topic.py — UserPromptSubmit: point at the wiki page (team, or Personal in Personal projects) when a prompt names its subject.

Arm map_topic only (wiki_ab.arm). Uses the wiki map cached by the session brief (load-context.py), so it
makes no server call; each page is pointed at once per session, at most 2 per prompt. Fails silent.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wiki_ab  # noqa: E402
from headless import is_headless  # noqa: E402

if is_headless():                               # claude -p: nobody reads the pointer
    sys.exit(0)

try:
    payload = json.load(sys.stdin)
except Exception:
    sys.exit(0)
session = payload.get("session_id", "")
if not session or wiki_ab.arm(session) != "map_topic":
    sys.exit(0)
prompt = payload.get("prompt", "")
# Only prompts a human typed: subagent hand-backs and task notifications fired 47 of 75 pointers on 101, and 1 of
# their 50 pages was read (2026-10-15). The hook gets a hand-back as "<agent-message ...>"; "Another Claude session
# sent a message:" is only the transcript's rendering, so hand-backs kept firing (230 of 405 pointers, 2026-12-05).
if prompt.lstrip().startswith(("Another Claude session sent a message", "<agent-message", "<task-notification>")):
    sys.exit(0)
# Pasted blocks are someone else's text, not the prompt's subject (101, 14 days to 2026-12-05: 20 of 124 pointers, 1 of 41 reads).
prompt = re.sub(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>", " ", prompt, flags=re.S)
pages = wiki_ab.load_cache(wiki_ab.root_for(payload.get("cwd", "")))
hits = wiki_ab.topic_matches(prompt, pages)
if not hits:
    sys.exit(0)
state = wiki_ab.CACHE.parent / "wiki-topic" / f"{session}.json"
try:
    done = set(json.loads(state.read_text()))
except (OSError, json.JSONDecodeError):
    done = set()
new = [p for p in hits if p["id"] not in done]
if not new:
    sys.exit(0)
try:
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps(sorted(done | {p["id"] for p in new})))
except OSError:
    pass
print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                         "additionalContext": wiki_ab.pointer_text(new)}}))
