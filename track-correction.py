#!/usr/bin/env python3
"""
mnemo UserPromptSubmit Hook — Correction Detector

Fires before Claude processes each user message. Scans the user's text for
correction markers (no/wrong/don't/undo…) and calls log_user_correction on
Mnemo so wrap_session gets an objective correction count via tool_events instead
of relying on model self-report.

Fail-open (any error → silent exit 0). Hard timeout: 600 ms.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mnemo_config  # noqa: E402
from headless import is_headless, is_machine_prompt  # noqa: E402

if is_headless():                               # a claude -p task prompt is not a user correction
    sys.exit(0)

# ---------------------------------------------------------------------------
# Read hook payload
# ---------------------------------------------------------------------------

try:
    payload = json.load(sys.stdin)
except Exception:
    sys.exit(0)

user_prompt: str = payload.get("prompt", "")
if not user_prompt or not user_prompt.strip():
    sys.exit(0)
if is_machine_prompt(user_prompt):              # hand-backs, task notifications: 22 of 90 "corrections" on 101 (2026-12-05)
    sys.exit(0)

claude_session_id: str = payload.get("session_id", "")

# ---------------------------------------------------------------------------
# Correction heuristic
# ---------------------------------------------------------------------------

try:
    from correction_detect import after_interrupt, is_correction  # noqa: E402
except Exception:
    sys.exit(0)

if not (is_correction(user_prompt) or after_interrupt(payload.get("transcript_path", ""), user_prompt)):
    sys.exit(0)

# ---------------------------------------------------------------------------
# Resolve config: plugin env vars > legacy env files
# ---------------------------------------------------------------------------

api_key = mnemo_config.api_key()
if not api_key:
    sys.exit(0)

_mnemo_base = mnemo_config.base_url()
CLI_BASE = _mnemo_base
# Note: project no longer resolved here — log_user_correction infers it server-side
# from the recovered tool action's session, which is more reliable than a cwd guess.

# ---------------------------------------------------------------------------
# Call log_user_correction (cold → /cli/*) ONLY.
#
# We deliberately do NOT also call record_lesson_miss here. That path was invoked
# with tool_name="unknown" and normalized_action=<the user's prompt prose>, which
# can never yield a derivable trigger — it only ever minted unvalidatable
# soft_instructions that clog the lesson store and never close the RL loop.
#
# log_user_correction already does the right thing server-side: it recovers the
# REAL last tool action for the session and, when that action is genuinely
# triggerable, drafts a lesson_miss with a specific trigger via _derive_triggers —
# the only path that can produce a guardrail able to pass replay precision.
#
# Uses urllib (stdlib), never httpx: this hook is launched by bare `python3` on
# PATH, so httpx is not guaranteed importable in the ambient venv (the same trap
# that silently broke wrap-session-bg.py). urllib always ships with Python3.
# ---------------------------------------------------------------------------

try:
    import urllib.request

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    if claude_session_id:
        headers["X-Session-Id"] = claude_session_id

    req = urllib.request.Request(
        CLI_BASE + "/cli/log_user_correction",
        data=b"{}",
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=2.0):
        pass

except Exception:
    pass  # fail-open

sys.exit(0)
