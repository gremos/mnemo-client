#!/usr/bin/env python3
"""skill-memories.py — inject the memories tagged `skill:<name>` when that skill loads.

PreToolUse on Skill covers skills Claude invokes (PostToolUse context never reached the model for Skill, probe
2026-12-12); UserPromptSubmit covers a typed /<skill>, which fires no tool hook.

Corrections to a skill are saved with `tags=["correction", "skill:<name>"]` (memsave step 1). Before this hook,
reading them back relied on Claude remembering to call get_memories, and in the 7 days to 2026-12-12 it never did
(0 of 58 recall/get_memories calls fleet-wide), so the skill loop captured corrections but never used them.
Interactive sessions only (headless.py). Fail-open: any error → exit 0.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brief_ab  # noqa: E402
import mnemo_config  # noqa: E402
from headless import is_headless, is_machine_prompt  # noqa: E402

LIMIT = 20
PREVIEW = 1000          # the server's maximum: a correction's "Correct:" part must not be cut off

if is_headless():                               # claude -p: hooks inject nothing (headless.py)
    sys.exit(0)
try:
    payload = json.load(sys.stdin)
except Exception:
    sys.exit(0)
event = payload.get("hook_event_name") or "PreToolUse"
if event == "UserPromptSubmit":                  # a typed /<skill> fires no Skill tool hook (probe 2026-12-12)
    prompt = str(payload.get("prompt") or "").strip()
    m = None if is_machine_prompt(prompt) else re.match(r"/([\w:.-]+)(?:\s|$)", prompt)   # not a /path
    skill = m.group(1) if m else ""
elif payload.get("tool_name") == "Skill":
    skill = str((payload.get("tool_input") or {}).get("skill") or "").strip().lstrip("/")
else:
    skill = ""
if not skill:
    sys.exit(0)
tags = sorted({f"skill:{skill}", f"skill:{skill.split(':')[-1]}"})   # plugin skills: "mnemo:memsave" → memsave

key, base = mnemo_config.api_key(), mnemo_config.base_url()
if not key:
    sys.exit(0)
deadline = time.time() + 3.5                    # the hook's own timeout is 5 s, Python start-up included
headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
           "Authorization": f"Bearer {key}", "X-Session-Id": payload.get("session_id", ""),
           "X-Tool-Name": "skill_memories"}


def _post(body: dict) -> tuple[dict, str]:
    req = urllib.request.Request(base + "/mcp/", data=json.dumps(body).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=max(0.2, deadline - time.time())) as r:
        raw = r.read().decode("utf-8", "replace")
        sid = r.headers.get("mcp-session-id", "")
    for line in raw.splitlines():               # SSE or plain JSON
        line = line[5:].strip() if line.startswith("data:") else line.strip()
        if line.startswith("{"):
            return json.loads(line), sid
    return {}, sid


def _get_memories(args: dict) -> list:
    res = _post({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                 "params": {"name": "get_memories", "arguments": args}})[0].get("result", {})
    if res.get("isError"):
        raise ValueError("get_memories tool error")
    out = json.loads((res.get("content") or [{}])[0].get("text", "[]"))
    return out if isinstance(out, list) else []


try:
    _, sid = _post({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                               "clientInfo": {"name": "skill-memories-hook", "version": "1.0"}}})
    if sid:
        headers["MCP-Session-Id"] = sid
    args = {"project": "*", "scope": "both", "tags": tags, "min_importance": 1, "limit": LIMIT}
    try:
        mems = _get_memories({**args, "preview_chars": PREVIEW})
    except Exception:                           # an older server rejects preview_chars
        mems = _get_memories(args)
except Exception:
    sys.exit(0)

mems = [{**m, "preview": m.get("preview") or m.get("content", "")} for m in mems
        if isinstance(m, dict) and m.get("type") != "episode"]
lines, omitted = brief_ab.full_lines(mems, budget=brief_ab.HOOK_CAP - 600)
if not lines:
    sys.exit(0)
text = "\n".join([
    f"[mnemo] Recorded corrections and decisions for skill `{skill}` — follow them over the skill's text where they "
    "conflict. If two or more make the same point, propose the smallest edit to the skill (no net line growth), "
    "show the diff, and apply it once the user approves:",
    *lines,
    *([f"    (+{omitted} more for this skill: get_memories(project='*', tags={tags}))"] if omitted else [])])
print(json.dumps({"hookSpecificOutput": {"hookEventName": event,
                                         "additionalContext": brief_ab.cap_text(text)}}))
