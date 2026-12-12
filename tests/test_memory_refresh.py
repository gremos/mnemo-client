"""Memories saved after a session's brief reach the running session (memory_refresh.py, memory-refresh.py).

101, 14 days to 2026-12-06: 11 of 13 interactive sessions stayed open more than 24 h and carried 99% of the typed
prompts; host01 saved 41 memories in that window (~3 a day). The brief is taken once at SessionStart, so those
sessions never saw them.
"""
import json
import pathlib
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from contract import served  # noqa: E402
import memory_refresh as mr  # noqa: E402
from test_headless import _run  # noqa: E402

PAYLOADS = pathlib.Path(__file__).parent / "payloads"
NOW = time.time()


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _mem(i, created=NOW, type_="decision", preview=None):
    return {"id": f"{i:08d}-2222-2222-2222-222222222222", "type": type_, "importance": 7, "project": "p",
            "preview": preview or f"memory-{i} body", "created_at": _iso(created)}


# ---- which memories are new --------------------------------------------------------------------------------------

def _state(since=NOW - 3600, known=()):
    return {"since": since, "checked": since, "known": list(known)}


def test_new_is_after_the_brief_and_not_already_shown():
    st = _state(known=[_mem(1)["id"]])
    mems = [_mem(1), _mem(2), _mem(3, created=NOW - 86400), _mem(4, type_="episode")]
    assert [m["id"] for m in mr.new_memories(mems, st, [])] == [_mem(2)["id"]]


def test_a_memory_saved_while_the_brief_was_fetched_still_counts():
    st = _state(since=NOW)
    assert mr.new_memories([_mem(5, created=NOW - 30)], st, [])   # clock skew / fetch race: SKEW seconds of slack


def test_a_memory_without_a_creation_time_is_skipped():
    m = {**_mem(6), "created_at": None}
    assert mr.new_memories([m, "junk"], _state(), []) == []


def test_memories_this_session_saved_are_skipped():
    own = _mem(7, preview="Wrong: x. Correct: y. Technology: git. When: always.")
    other = _mem(8)
    saved = ["Wrong: x.  Correct: y. Technology: git. When: always. Why: because."]
    assert [m["id"] for m in mr.new_memories([own, other], _state(), saved)] == [other["id"]]


def test_self_saved_reads_save_memory_calls_from_the_transcript(tmp_path):
    t = tmp_path / "t.jsonl"
    recs = [
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "mcp__mnemo__save_memory",
                                                         "input": {"content": "remember this fact", "type": "note"}}]}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash",
                                                         "input": {"command": "echo save_memory"}}]}},
        "not json",
    ]
    t.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in recs))
    assert mr.self_saved(str(t)) == ["remember this fact"]
    assert mr.self_saved(str(tmp_path / "missing.jsonl")) == []


# ---- throttle, state, text ---------------------------------------------------------------------------------------

def test_due_every_interval():
    assert mr.due(_state(since=NOW - mr.INTERVAL - 1), NOW)
    assert not mr.due(_state(since=NOW - 60), NOW)


def test_state_round_trip_is_private(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path))
    mr.mark_brief("s1", [_mem(1)["id"]], NOW)
    st = mr.load("s1")
    assert st == {"since": NOW, "checked": NOW, "known": [_mem(1)["id"]], "arm": "full", "project": ""}
    assert (mr._file("s1").stat().st_mode & 0o777) == 0o600
    assert mr.load("other") is None


def test_text_fits_one_hook_and_leaves_the_rest_for_the_next_check():
    mems = [_mem(i, preview="z" * 390) for i in range(100)]
    out, shown = mr.injection_text(mems)
    assert out.startswith(mr.HEADER) and len(out) <= 9800
    assert 0 < len(shown) < 100 and out.count("\n    •") == len(shown)
    assert f"+{100 - len(shown)} more" in out


def test_self_saved_includes_the_session_subagents(tmp_path):
    t = tmp_path / "sess.jsonl"
    t.write_text("")
    sub = tmp_path / "sess" / "subagents" / "agent-1.jsonl"
    sub.parent.mkdir(parents=True)
    sub.write_text(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use",
                   "name": "mcp__mnemo__save_memory", "input": {"content": "saved by a subagent"}}]}}) + "\n")
    assert mr.self_saved(str(t)) == ["saved by a subagent"]


# ---- the hook, end to end ----------------------------------------------------------------------------------------

class _MCP(BaseHTTPRequestHandler):
    calls: list = []
    MEMS: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        p = body.get("params", {})
        _MCP.calls.append((p.get("name") or body.get("method"), p.get("arguments", {}), dict(self.headers)))
        text = json.dumps(served(_MCP.MEMS) if p.get("name") == "get_memories" else [])
        out = f"data: {json.dumps({'jsonrpc': '2.0', 'id': body.get('id'), 'result': {'content': [{'type': 'text', 'text': text}]}})}\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(out.encode())

    def log_message(self, *a):
        pass


@pytest.fixture
def srv(tmp_path):
    _MCP.calls, _MCP.MEMS = [], [_mem(1), _mem(2)]
    s = HTTPServer(("127.0.0.1", 0), _MCP)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    (tmp_path / ".mnemo.env").write_text(f"MNEMO_BASE_URL=http://127.0.0.1:{s.server_port}\nMNEMO_HOOK_KEY=k\n")
    (tmp_path / "pd").mkdir()
    yield s
    s.shutdown()


def _hook(tmp_path, prompt="what next", arm="full", entry="cli", session="s1"):
    payload = {"session_id": session, "prompt": prompt, "cwd": str(tmp_path),
               "transcript_path": str(tmp_path / "t.jsonl"), "hook_event_name": "UserPromptSubmit"}
    out = _run("memory-refresh.py", tmp_path, payload, entry, {"MNEMO_BRIEF_ARM": arm})
    return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out.strip() else ""


def _seed(tmp_path, monkeypatch, checked_ago=mr.INTERVAL + 5, known=(_mem(1)["id"],)):
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path / "pd"))
    mr.mark_brief("s1", list(known), NOW - 3600)
    st = mr.load("s1")
    st["checked"] = time.time() - checked_ago
    mr.save("s1", st)


def test_hook_injects_new_memories_once(tmp_path, monkeypatch, srv):
    _seed(tmp_path, monkeypatch)
    out = _hook(tmp_path)
    assert out.startswith(mr.HEADER) and "memory-2 body" in out and "memory-1 body" not in out
    got = [c for c in _MCP.calls if c[0] == "get_memories"]
    assert got and got[0][1]["project"] == "*" and got[0][2].get("X-Session-Id") == "s1"
    assert _mem(2)["id"] in mr.load("s1")["known"]
    st = mr.load("s1")
    st["checked"] = 0
    mr.save("s1", st)
    assert _hook(tmp_path) == ""                    # already shown: not again


def test_a_burst_over_the_cap_comes_in_later_checks(tmp_path, monkeypatch, srv):
    _MCP.MEMS = [_mem(i, preview=f"burst-{i} " + "z" * 380) for i in range(40)]
    _seed(tmp_path, monkeypatch, known=())
    first = _hook(tmp_path)
    shown = first.count("\n    •")
    assert 0 < shown < 40 and len(mr.load("s1")["known"]) == shown
    st = mr.load("s1")
    st["checked"] = 0
    mr.save("s1", st)
    assert _hook(tmp_path).count("\n    •") == min(40 - shown, shown)


def test_hook_waits_for_the_interval(tmp_path, monkeypatch, srv):
    _seed(tmp_path, monkeypatch, checked_ago=60)
    assert _hook(tmp_path) == "" and _MCP.calls == []


@pytest.mark.parametrize("kw", [{"arm": "brief"}, {"entry": "sdk-cli"}, {"session": "never-briefed"}])
def test_hook_stays_silent_without_a_full_brief(tmp_path, monkeypatch, srv, kw):
    _seed(tmp_path, monkeypatch)
    assert _hook(tmp_path, **kw) == "" and _MCP.calls == []


def test_hook_skips_machine_prompts(tmp_path, monkeypatch, srv):
    _seed(tmp_path, monkeypatch)
    prompt = json.loads((PAYLOADS / "handback.json").read_text())["prompt"]
    assert _hook(tmp_path, prompt=prompt) == "" and _MCP.calls == []


def test_server_down_is_silent_and_not_retried_every_prompt(tmp_path, monkeypatch, srv):
    _seed(tmp_path, monkeypatch)
    (tmp_path / ".mnemo.env").write_text("MNEMO_BASE_URL=http://127.0.0.1:9\nMNEMO_HOOK_KEY=k\n")
    assert _hook(tmp_path) == ""
    assert not mr.due(mr.load("s1"), time.time())


def test_load_context_records_the_brief(tmp_path, monkeypatch, srv):
    """The full brief's memory ids and start time become the session's refresh state."""
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path / "pd"))
    payload = {"session_id": "s9", "cwd": str(tmp_path), "source": "startup", "hook_event_name": "SessionStart"}
    t0 = time.time()
    _run("load-context.py", tmp_path, payload, "cli", {"MNEMO_BRIEF_ARM": "full"})
    st = mr.load("s9")
    assert st and set(st["known"]) == {_mem(1)["id"], _mem(2)["id"]} and t0 - 5 <= st["since"] <= time.time()
    _run("load-context.py", tmp_path, {**payload, "session_id": "s10"}, "cli", {"MNEMO_BRIEF_ARM": "brief"})
    assert mr.load("s10") is None


def test_a_failed_brief_still_starts_the_refresh(tmp_path, monkeypatch, srv):
    """No brief (server down at start): the session refreshes with what is saved from then on."""
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path / "pd"))
    (tmp_path / ".mnemo.env").write_text("MNEMO_BASE_URL=http://127.0.0.1:9\nMNEMO_HOOK_KEY=k\n")
    t0 = time.time()
    _run("load-context.py", tmp_path, {"session_id": "s11", "cwd": str(tmp_path), "source": "startup"}, "cli",
         {"MNEMO_BRIEF_ARM": "full"})
    st = mr.load("s11")
    assert st and st["known"] == [] and t0 - 5 <= st["since"] <= time.time()
