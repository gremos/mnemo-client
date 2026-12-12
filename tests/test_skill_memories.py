"""A skill's recorded corrections reach Claude when the skill loads (skill-memories.py, PreToolUse on Skill).

Fleet audit 2026-12-12: the server held 8 `skill:<name>` corrections, yet of
58 recall/get_memories calls across every profile in 7 days none asked for a `skill:` tag: the global rule "project
skills learn from Mnemo" relied on Claude remembering to look, so the loop never read what it captured.
"""
import json
import pathlib
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from contract import served  # noqa: E402
from test_headless import _run  # noqa: E402


def _mem(i, tags, content=None, type_="anti-pattern"):
    return {"id": f"{i:08d}-3333-3333-3333-333333333333", "type": type_, "importance": 9, "project": "p",
            "tags": tags, "preview": content or f"Wrong: step {i}. Correct: other step {i}.",
            "created_at": "2026-12-09T10:00:00+00:00"}


class _MCP(BaseHTTPRequestHandler):
    calls: list = []
    MEMS: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        p = body.get("params", {})
        _MCP.calls.append((p.get("name") or body.get("method"), p.get("arguments", {}), dict(self.headers)))
        mems = []
        if p.get("name") == "get_memories":         # the server's `tags &&` overlap filter
            want = set(p.get("arguments", {}).get("tags") or [])
            cut = p.get("arguments", {}).get("preview_chars") or 200      # the server cuts preview to this
            mems = [{**m, "preview": m["preview"][:cut]} for m in _MCP.MEMS if want & set(m["tags"])]
        res = {"content": [{"type": "text", "text": json.dumps(served(mems))}]}
        out = f"data: {json.dumps({'jsonrpc': '2.0', 'id': body.get('id'), 'result': res})}\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(out.encode())

    def log_message(self, *a):
        pass


@pytest.fixture
def srv(tmp_path):
    _MCP.calls = []
    _MCP.MEMS = [_mem(1, ["correction", "skill:deploy-check"]),
                 _mem(2, ["correction", "skill:deploy-check"], content="Wrong: " + "long text " * 80 + "END"),
                 _mem(3, ["correction", "skill:other"]),
                 _mem(4, ["skill:memsave"], type_="decision")]
    s = HTTPServer(("127.0.0.1", 0), _MCP)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    (tmp_path / ".mnemo.env").write_text(f"MNEMO_BASE_URL=http://127.0.0.1:{s.server_port}\nMNEMO_HOOK_KEY=k\n")
    (tmp_path / "pd").mkdir()
    yield s
    s.shutdown()


def _hook(tmp_path, tool_input, tool="Skill", entry="cli"):
    payload = {"session_id": "s1", "cwd": str(tmp_path), "hook_event_name": "PreToolUse",
               "tool_name": tool, "tool_input": tool_input}
    out = _run("skill-memories.py", tmp_path, payload, entry)
    return json.loads(out)["hookSpecificOutput"] if out.strip() else None


def test_the_skills_corrections_are_injected_in_full(tmp_path, srv):
    out = _hook(tmp_path, {"skill": "deploy-check"})
    assert out["hookEventName"] == "PreToolUse"
    text = out["additionalContext"]
    assert "deploy-check" in text and "Wrong: step 1" in text
    assert "END" in text                                # full content, not a cut preview
    assert "other step 3" not in text                  # another skill's correction stays out
    name, args, headers = next(c for c in _MCP.calls if c[0] == "get_memories")
    assert args["project"] == "*" and "skill:deploy-check" in args["tags"]
    assert headers.get("X-Tool-Name") == "skill_memories"   # counted in tool_events: the loop is measurable


def test_a_plugin_skill_matches_its_bare_name_too(tmp_path, srv):
    text = _hook(tmp_path, {"skill": "mnemo:memsave"})["additionalContext"]
    assert "step 4" in text


def test_silent_when_the_skill_has_no_memories(tmp_path, srv):
    assert _hook(tmp_path, {"skill": "review-spec"}) is None


def test_silent_for_other_tools_or_no_skill_name(tmp_path, srv):
    assert _hook(tmp_path, {"command": "ls"}, tool="Bash") is None
    assert _hook(tmp_path, {}) is None


def test_headless_runs_stay_silent(tmp_path, srv):
    """headless.py contract: a `claude -p` run gets no injected context."""
    assert _hook(tmp_path, {"skill": "deploy-check"}, entry="sdk-cli") is None


def test_only_a_slash_command_counts_as_a_typed_skill(tmp_path, srv):
    base = {"session_id": "s1", "cwd": str(tmp_path), "hook_event_name": "UserPromptSubmit"}
    for prompt in ("/home/user/notes.txt please read", "/deploy-check/x"):
        assert not _run("skill-memories.py", tmp_path, {**base, "prompt": prompt}, "cli").strip(), prompt
    assert not [c for c in _MCP.calls if c[0] == "get_memories"]       # no server round-trip either
    assert _run("skill-memories.py", tmp_path, {**base, "prompt": "/deploy-check"}, "cli").strip()


def test_memories_that_do_not_fit_are_counted(tmp_path, srv):
    _MCP.MEMS = [_mem(i, ["skill:deploy-check"], content="Wrong: " + "x " * 600) for i in range(30)]
    text = _hook(tmp_path, {"skill": "deploy-check"})["additionalContext"]
    assert "more for this skill" in text


def test_fails_open_when_the_server_is_down(tmp_path):
    (tmp_path / ".mnemo.env").write_text("MNEMO_BASE_URL=http://127.0.0.1:9\nMNEMO_HOOK_KEY=k\n")
    assert _hook(tmp_path, {"skill": "deploy-check"}) is None


def test_a_typed_skill_gets_them_on_prompt_submit(tmp_path, srv):
    """A typed /<skill> fires no Skill tool hook (probe 2026-12-12), only UserPromptSubmit."""
    payload = {"session_id": "s1", "cwd": str(tmp_path), "hook_event_name": "UserPromptSubmit",
               "prompt": "/deploy-check run it on staging"}
    out = json.loads(_run("skill-memories.py", tmp_path, payload, "cli"))["hookSpecificOutput"]
    assert out["hookEventName"] == "UserPromptSubmit" and "Wrong: step 1" in out["additionalContext"]
    payload["prompt"] = "please run deploy-check"
    assert not _run("skill-memories.py", tmp_path, payload, "cli").strip()


def test_registered_on_skill_pre_tool_use():
    """PostToolUse context never reached the model for Skill (probe 2026-12-12); PreToolUse context does."""
    hooks = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())["hooks"]["PreToolUse"]
    entry = next(h for h in hooks if h["matcher"] == "Skill")
    assert any(a.endswith("/skill-memories.py") for a in entry["hooks"][0]["args"])
    typed = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())["hooks"]["UserPromptSubmit"]
    assert any(a.endswith("/skill-memories.py") for g in typed for h in g["hooks"] for a in h.get("args", []))
