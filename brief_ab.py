"""brief_ab.py — which session brief a session gets (Mnemo knowledge-delivery ticket 27, 2026-11-22).

Prompt replay on 40 real prompts that need a stored memory: the old brief (15 memories, 80-char previews) scored like
no memory; the whole curated catalog at session start scored 77.5% vs 2.5% without memory (Sonnet 5.5); per-prompt
retrieval 40-52% (it found the needed memory only ~55% of the time). Curated stores are small (~80-150 memories), so
the full arm shows all of them. Arms are stable per session. Since 2026-12-12 half the sessions get h4 (other
projects' memories as one index line, Mnemo r5 replay) for the live A/B against full.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

ARMS = ("brief", "full", "h4")
H4_SHARE = 50           # % of sessions on h4 (live A/B vs full, 2026-12-12); "brief" is retired, forced only
INDEX_CHARS = 120       # h4: one line per other project's memory (Mnemo r5 replay: non-inferior, 41% fewer chars)
FULL_BUDGET = 64000     # chars (~16k tokens, cached after the first turn): room for a ~150-memory store at 400 chars, as
                        # replayed; lessons and pending keep their own budgets
PAGE = {"limit": 200, "preview_chars": 400}   # Mnemo server >= ticket 27: whole memories, bigger page
OLD_CAP = 50            # get_memories' cap on older servers


def arm(session_id: str) -> str:
    forced = os.environ.get("MNEMO_BRIEF_ARM")      # tests / live verification only
    if forced in ARMS:
        return forced
    h = int(hashlib.sha256(("brief:" + (session_id or "")).encode()).hexdigest(), 16)
    return "h4" if h % 100 < H4_SHARE else "full"


def whole(arm_name: str) -> bool:
    """Arms that fetch the whole catalog and show it through the brief-part hooks."""
    return arm_name in ("full", "h4")


H4_NOTE = ("    (Memories from other projects show one summary line with their id; get_memory(id) returns the full "
           "text. Read one when it could change what you do.)")


def h4_rows(mems: list[dict], project: str) -> list[dict]:
    """h4: this project's and __global__ memories keep their preview; every other project's becomes
    `id=<id> <first INDEX_CHARS chars>…`. get_memories rows carry no project, so the fetch decides: merge list 0
    (this project) and 1 (__global__) stay whole; a row that does name its project is judged by it."""
    keep = {str(project or "").lower(), "__global__"}
    out = []
    for m in mems:
        if (not isinstance(m, dict) or str(m.get("project") or "").lower() in keep
                or ("project" not in m and m.get("_src", 0) <= 1)):
            out.append(m)
            continue
        text = " ".join(str(m.get("preview", "")).split())
        short = text[:INDEX_CHARS] + ("…" if len(text) > INDEX_CHARS else "")
        out.append({**m, "preview": f"id={m.get('id', '?')} {short}"})
    return out


def merge(*lists: list[dict]) -> list[dict]:
    """First occurrence wins; each row keeps `_src`, the index of the list it came from, so full_lines keeps this
    project's memories (list 0) ahead of the cross-project ones when the budget cuts."""
    seen, out = set(), []
    for src, lst in enumerate(lists):
        for m in lst or []:
            if not isinstance(m, dict):
                continue
            k = m.get("id") or m.get("preview")
            if k not in seen:
                seen.add(k)
                out.append({**m, "_src": src})
    return out


def full_lines(mems: list[dict], budget: int = FULL_BUDGET) -> tuple[list[str], int]:
    """One line per memory, full preview, anti-patterns and decisions first; returns (lines, omitted)."""
    prio = {"anti-pattern": 0, "decision": 1, "primer": 2, "solution": 3, "command": 4, "note": 5}

    def _imp(m: dict) -> int:                     # a malformed row must not cost the whole brief
        try:
            return int(m.get("importance") or 0)
        except (TypeError, ValueError):
            return 0

    kept = [m for m in mems if isinstance(m, dict) and m.get("type") != "episode"]
    ordered = sorted(kept, key=lambda m: (m.get("_src", 0), prio.get(str(m.get("type", "note")), 5), -_imp(m)))
    lines, used = [], 0
    for m in ordered:
        date = str(m.get("created_at") or "")[:10]
        meta = ", ".join(x for x in (str(m.get("type", "note")), str(m.get("project") or ""), date) if x)
        line = f"    • [{meta}] {' '.join(str(m.get('preview', '')).split())}"
        if used + len(line) > budget:
            break
        lines.append(line)
        used += len(line)
    return lines, len(ordered) - len(lines)


# ---- parts: Claude Code caps each hook's injected context at 10,000 chars (over it: a 2 KB preview + file path) ----
PART_CHARS = 9500       # per part, header included
MAX_PARTS = 7           # brief-part.py hooks registered in plugin.json (7 x 9.5k covers FULL_BUDGET)
PARTS_DIR = Path(os.environ.get("CLAUDE_PLUGIN_DATA", os.path.expanduser("~/.mnemo"))) / "brief-parts"


def split_parts(lines: list[str], max_chars: int = PART_CHARS) -> list[str]:
    """Memory lines -> part texts, each under max_chars, each with its own header."""
    chunks, cur, used = [], [], 0
    for line in lines:
        if cur and used + len(line) + 1 > max_chars - 200:
            chunks.append(cur)
            cur, used = [], 0
        cur.append(line[: max_chars - 300])
        used += len(line) + 1
    if cur:
        chunks.append(cur)
    n = len(chunks)
    return [f"[mnemo] Stored memories, part {i + 1}/{n} — facts and decisions from past sessions; use the ones that "
            f"apply:\n" + "\n".join(c) for i, c in enumerate(chunks)]


def _parts_file(session_id: str) -> Path:
    return PARTS_DIR / (hashlib.sha256((session_id or "").encode()).hexdigest()[:24] + ".json")


HOOK_CAP = 9800         # one hook's injected context must stay under Claude Code's 10,000-char cap
KEEP_SECONDS = 3600     # parts files hold memory text: kept an hour, private to the user


def cap_text(text: str, cap: int = HOOK_CAP) -> str:
    """Last guard for one hook's output: over the cap, Claude Code would swap it for a 2 KB preview."""
    if len(text) <= cap:
        return text
    cut = text[: cap - 60]
    return cut[: cut.rfind("\n") if "\n" in cut else len(cut)] + "\n  (brief cut to fit the 10k hook cap)"


def write_parts(session_id: str, parts: list[str]) -> None:
    PARTS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(PARTS_DIR, 0o700)
    now = time.time()
    for old in list(PARTS_DIR.glob("*.json")) + list(PARTS_DIR.glob("*.tmp")):   # earlier sessions, broken writes
        try:
            if now - old.stat().st_mtime > KEEP_SECONDS:
                old.unlink()
        except OSError:
            pass
    f = _parts_file(session_id)
    tmp = f.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(json.dumps({"written": now, "parts": parts}))
    os.replace(tmp, f)


def read_part(session_id: str, n: int, wait: float = 7.0, started: float | None = None, slack: float = 3.0) -> str | None:
    """Part n (1-based) written for this session start. load-context.py runs in parallel with the part hooks, so
    wait up to `wait` seconds; a file written more than `slack` seconds before this part started belongs to an
    earlier start of the same session (/resume, /clear) and is skipped."""
    t0 = time.time() if started is None else started
    f, deadline = _parts_file(session_id), time.time() + wait
    while True:
        try:
            d = json.loads(f.read_text())
            if float(d.get("written", 0)) >= t0 - slack:
                parts = d.get("parts") or []
                part = parts[n - 1] if 0 < n <= len(parts) else None
                return part if isinstance(part, str) else None
        except (OSError, ValueError, AttributeError, TypeError):   # wrong shape = no part: fail silent
            pass
        if time.time() >= deadline:
            return None
        time.sleep(0.1)
