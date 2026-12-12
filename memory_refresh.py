"""memory_refresh.py — memories saved after a session's brief, for the running session (memory-refresh.py).

The brief is a snapshot taken at SessionStart (load-context.py), and sessions stay open for days: on 101, 14 days to
2026-12-06, 11 of 13 interactive sessions stayed open more than 24 h and carried 99% of the typed prompts, while
host01 saved 41 memories (~3 a day). load-context.py records the full brief's memory ids and start time here; the
UserPromptSubmit hook checks at most every INTERVAL seconds and injects the memories created since that are not
already in context. Whole-catalog arms only (brief_ab.whole: full, h4), so the brief A/B stays clean.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime
from pathlib import Path

import brief_ab

INTERVAL = 1800          # seconds between server checks in one session
SKEW = 120               # a memory saved while the brief was fetched, or a client/server clock skew
KEEP_SECONDS = 30 * 86400
HEADER = ("[mnemo] New memories since this session's brief (saved by other sessions or after it started) — "
          "use the ones that apply:")


def _dir() -> Path:
    return Path(os.environ.get("CLAUDE_PLUGIN_DATA", os.path.expanduser("~/.mnemo"))) / "memory-refresh"


def _file(session_id: str) -> Path:
    return _dir() / (hashlib.sha256((session_id or "").encode()).hexdigest()[:24] + ".json")


def save(session_id: str, state: dict) -> None:
    d = _dir()
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    f = _file(session_id)
    tmp = f.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(json.dumps(state))
    os.replace(tmp, f)


def _prune() -> None:
    """Ended sessions' files, and broken writes."""
    now, d = time.time(), _dir()
    for old in (list(d.glob("*.json")) + list(d.glob("*.tmp"))) if d.is_dir() else []:
        try:
            if now - old.stat().st_mtime > KEEP_SECONDS:
                old.unlink()
        except OSError:
            pass


def mark_brief(session_id: str, ids: list[str], since: float, arm: str = "full", project: str = "") -> None:
    """A new brief (startup, resume, clear, compact) starts the session's state over; the arm and project it used
    decide how later memories are shown (h4: other projects' as index lines)."""
    _prune()
    save(session_id, {"since": since, "checked": since, "known": sorted({i for i in ids if i}), "arm": arm,
                      "project": project})


def load(session_id: str) -> dict | None:
    try:
        st = json.loads(_file(session_id).read_text())
        if not isinstance(st, dict) or not isinstance(st.get("known", []), list):
            return None
        float(st["since"]), float(st.get("checked", 0))     # wrong types = no state, never a traceback in due()
        return st
    except (OSError, ValueError, KeyError, TypeError):
        return None


def due(state: dict, now: float) -> bool:
    return now - float(state.get("checked", 0)) >= INTERVAL


def _created(m: dict) -> float | None:
    try:
        return datetime.fromisoformat(str(m.get("created_at"))).timestamp()
    except (TypeError, ValueError):
        return None


def _norm(s: str) -> str:
    return " ".join(str(s).split())


def self_saved(transcript_path: str) -> list[str]:
    """Contents of this session's own save_memory calls, its subagents' included (<session>/subagents/*.jsonl):
    those memories are in context already."""
    if not transcript_path:
        return []
    t = Path(transcript_path)
    out: list[str] = []
    for f in [t, *sorted(t.with_suffix("").joinpath("subagents").glob("*.jsonl"))]:
        _saved_in(f, out)
    return out


def _saved_in(path: Path, out: list[str]) -> None:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if "save_memory" not in line:
                    continue
                try:
                    content = json.loads(line).get("message", {}).get("content", [])
                except (ValueError, AttributeError):
                    continue
                for b in content if isinstance(content, list) else []:
                    if isinstance(b, dict) and b.get("type") == "tool_use" \
                            and str(b.get("name", "")).endswith("save_memory"):
                        text = (b.get("input") or {}).get("content")
                        if isinstance(text, str) and text:
                            out.append(text)
    except OSError:
        pass


def new_memories(mems: list, state: dict, saved: list[str]) -> list[dict]:
    known, since = set(state.get("known", [])), float(state.get("since", 0)) - SKEW
    own = [_norm(s) for s in saved]
    out = []
    for m in mems:
        if not isinstance(m, dict) or m.get("type") == "episode" or m.get("id") in known:
            continue
        created = _created(m)
        if created is None or created < since:
            continue
        head = _norm(m.get("preview", ""))[:60]
        if head and any(s.startswith(head) for s in own):
            continue
        out.append(m)
    return out


def injection_text(mems: list[dict], arm: str = "full", project: str = "") -> tuple[str, list[dict]]:
    """(hook text, the memories it shows): what does not fit one hook comes in the next check."""
    lines, shown, used = [], [], 0
    for m in mems:
        line = brief_ab.full_lines(brief_ab.h4_rows([m], project) if arm == "h4" else [m])[0]
        if not line:
            continue
        if used + len(line[0]) > brief_ab.HOOK_CAP - 400:
            break
        lines.append(line[0])
        shown.append(m)
        used += len(line[0])
    out = [HEADER, *lines]
    if len(shown) < len(mems):
        out.append(f"    (+{len(mems) - len(shown)} more in the next check, or call get_memories now)")
    return brief_ab.cap_text("\n".join(out)), shown
