#!/usr/bin/env python3
"""memory-refresh.py — UserPromptSubmit: inject memories saved since this session's brief (memory_refresh.py).

At most one server check per INTERVAL per session; full brief arm, typed prompts and briefed sessions only.
Fail-open: any error → silent exit 0, and the next check waits a full interval.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brief_ab  # noqa: E402
import memory_refresh as mr  # noqa: E402
from headless import is_headless, is_machine_prompt  # noqa: E402

if is_headless():                               # claude -p: nobody reads it
    sys.exit(0)
try:
    payload = json.load(sys.stdin)
except Exception:
    sys.exit(0)
session = payload.get("session_id", "")
if not session or brief_ab.arm(session) != "full" or is_machine_prompt(payload.get("prompt", "")):
    sys.exit(0)
state = mr.load(session)
now = time.time()
deadline = now + 3.5                            # the hook's own timeout is 5 s, Python start-up included
if not state or not mr.due(state, now):         # no state = this session's brief predates the hook
    sys.exit(0)
state["checked"] = now                          # before the call: a down server is not retried on every prompt
try:
    mr.save(session, state)
except OSError:
    sys.exit(0)


def _env() -> dict:
    for path in (os.path.expanduser("~/.claude/skills/mnemo/.env"), os.path.expanduser("~/.mnemo.env")):
        try:
            out = {}
            for line in open(path):
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip()
            return out
        except Exception:
            pass
    return {}


_e = _env()
key = (os.environ.get("CLAUDE_PLUGIN_OPTION_API_TOKEN") or os.getenv("MNEMO_HOOK_KEY") or _e.get("MNEMO_HOOK_KEY")
       or os.getenv("MNEMO_ADMIN_TOKEN") or _e.get("MNEMO_ADMIN_TOKEN")
       or os.getenv("MNEMO_API_KEY") or _e.get("MNEMO_API_KEY", ""))
base = (os.environ.get("CLAUDE_PLUGIN_OPTION_SERVER_URL")
        or (os.getenv("MNEMO_BASE_URL") or _e.get("MNEMO_BASE_URL", "")).rstrip("/")
        or os.getenv("MCP_URL", "").replace("/mcp/", "").rstrip("/")
        or f"http://{os.getenv('MNEMO_HOST') or _e.get('MNEMO_HOST', 'localhost')}:"
           f"{os.getenv('MNEMO_PORT') or _e.get('MNEMO_PORT', '80')}").rstrip("/")
if not key:
    sys.exit(0)
headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
           "Authorization": f"Bearer {key}", "X-Session-Id": session, "X-Tool-Name": "memory_refresh"}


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
    c = res.get("content") or [{}]
    out = json.loads(c[0].get("text", "[]"))
    return out if isinstance(out, list) else []


try:
    _, sid = _post({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                               "clientInfo": {"name": "memory-refresh-hook", "version": "1.0"}}})
    if sid:
        headers["MCP-Session-Id"] = sid
    args = {"scope": "both", "min_importance": 1, "project": "*"}   # the brief's cross-project list
    try:
        mems = _get_memories({**args, **brief_ab.PAGE})
    except Exception:                           # an older server rejects preview_chars (as in load-context.py)
        mems = _get_memories({**args, "limit": brief_ab.OLD_CAP})
    new = mr.new_memories(mems, state, [])
    if new:                                     # read the transcript only when there is something to filter
        new = mr.new_memories(new, state, mr.self_saved(payload.get("transcript_path", "")))
except Exception:
    sys.exit(0)
if not new:
    sys.exit(0)
text, shown = mr.injection_text(new)
if not shown:
    sys.exit(0)
state["known"] = sorted(set(state.get("known", [])) | {m["id"] for m in shown if m.get("id")})
try:
    mr.save(session, state)
except OSError:
    sys.exit(0)
print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}))
