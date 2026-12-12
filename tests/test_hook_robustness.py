"""Every hook registered in plugin.json fails silent on bad local state and stays under the per-hook cap.

Retro 2026-12-06 (2.6.9 review): a corrupt wiki snapshot made wiki-topic.py print a traceback and exit 1, a pruning
race lost a session's snapshot, and the removed-pages line had no cap. Each was found by a reviewer, not a test.
Each case corrupts ONE state file a hook reads and keeps the others valid, so the hook reaches the read (corrupting
everything at once let the topic and memory-refresh reads go untested). No server is reachable. A hook must exit 0
with an empty stderr and inject at most brief_ab.HOOK_CAP characters; the "huge" case drives the largest output.
"""
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import brief_ab  # noqa: E402

SID = "robust-session"
_H = hashlib.sha256(SID.encode()).hexdigest()[:24]
PROMPT = "is sys01 healthy after the sys02 change?"


def _valid(wiki: pathlib.Path, huge: bool) -> dict:
    """A valid value for every state file a hook reads (huge: valid but as large as it can get)."""
    n, s = (3000, "s " * 300) if huge else (1, "mail server")
    pages = [{"id": "platforms/sys01", "title": "SYS01 — example.gr Mail Server", "domain": "platforms",
              "path": str(wiki / "wiki" / "platforms" / "sys01.md"), "summary": s}]
    pages += [{"id": f"x/p{i}", "title": f"Page {i}", "domain": "x", "path": "/nope", "summary": s} for i in range(n - 1)]
    rows = [["platforms/", "sys01", s]] + [["x/", f"p{i}", s] for i in range(n - 1)]
    return {"config.json": {"pc_id": "pc-robust"},
            "wiki-map.json": pages,
            f"wiki-map-state/{SID}.json": {"root": str(wiki), "sig": [0, 0], "rows": rows},   # sig differs: delta path
            f"wiki-topic/{SID}.json": [f"x/p{i}" for i in range(n)],
            f"memory-refresh/{_H}.json": {"since": 0, "checked": 0, "known": [f"m{i}" for i in range(n)]},
            f"brief-parts/{_H}.json": {"written": time.time() + 60, "parts": ["  • memory " + s * (40 if huge else 1)] * 7}}


# The state files each hook reads (grep CLAUDE_PLUGIN_DATA and the modules it imports).
READS = {"load-context.py": ["config.json"],
         "wiki-map.py": ["wiki-map.json", f"wiki-map-state/{SID}.json"],
         "brief-part.py": [f"brief-parts/{_H}.json"],
         "guard-action.py": [],
         "track-correction.py": [],
         "wiki-topic.py": ["wiki-map.json", f"wiki-map-state/{SID}.json", f"wiki-topic/{SID}.json"],
         "memory-refresh.py": [f"memory-refresh/{_H}.json"],
         "skill-memories.py": []}
BAD = {"missing": None, "truncated": "{tru", "list": "[]", "null": "null",
       "wrong-types": json.dumps({"since": "x", "checked": None, "known": 5, "written": "x", "parts": 5, "root": 5,
                                  "sig": 5, "rows": [["a"]], "pc_id": 5, "id": 5})}


def _hooks():
    d = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
    out = []
    for event, groups in d["hooks"].items():
        for g in groups:
            for h in g["hooks"]:
                args = [a.replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT)) for a in h.get("args", [h["command"]])]
                name = pathlib.Path(args[0]).name
                if event == "SessionEnd":                       # detaches the wrap: covered by test_wrap_*
                    continue
                if name == "brief-part.py" and args[1:] != ["1"]:
                    continue                                    # parts 2-7 run the same code; a bad file waits 7 s
                assert name in READS, f"new hook {name}: add the state files it reads to READS"
                out.append((event, args, name))
    return out


CASES = [pytest.param(e, a, target, bad, id=f"{n}:{target}:{bad}")
         for e, a, n in _hooks() for target in READS[n] for bad in BAD]
CASES += [pytest.param(e, a, None, "huge", id=f"{n}:huge") for e, a, n in _hooks()]


def _payload(event, tmp_path):
    base = {"session_id": SID, "cwd": str(tmp_path), "transcript_path": str(tmp_path / "t.jsonl")}
    return {"SessionStart": {**base, "source": "startup"},
            "UserPromptSubmit": {**base, "prompt": PROMPT},
            "PreToolUse": {**base, "tool_name": "Bash", "tool_input": {"command": "ls"}}}[event]


@pytest.mark.parametrize("event,args,target,bad", CASES)
def test_hook_fails_silent_on_bad_state(tmp_path, event, args, target, bad):
    wiki, pd = tmp_path / "xo-wiki", tmp_path / "pd"
    (wiki / "wiki" / "platforms").mkdir(parents=True)
    (wiki / "wiki" / "platforms" / "sys01.md").write_text("# SYS01 — example.gr Mail Server\nbody\n")
    (wiki / "index.md").write_text("# W\n\n## platforms/\n- [[platforms/sys01]] — mail server, now Premium SSD\n")
    for f, v in _valid(wiki, bad == "huge").items():
        (pd / f).parent.mkdir(parents=True, exist_ok=True)
        (pd / f).write_text(json.dumps(v))
    if target:
        (pd / target).unlink()
        if BAD[bad] is not None:
            (pd / target).write_text(BAD[bad])
    (tmp_path / ".mnemo.env").write_text("MNEMO_BASE_URL=http://127.0.0.1:9\nMNEMO_HOOK_KEY=k\n")   # refused port
    env = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "CLAUDE_PLUGIN_DATA": str(pd),
           "MNEMO_WIKI_DIR": str(wiki), "CLAUDE_CODE_ENTRYPOINT": "cli",
           "MNEMO_WIKI_ARM": "map_topic", "MNEMO_BRIEF_ARM": "full"}
    cmd = args if args[0].endswith(("python3", "sh")) else [sys.executable, *args]
    r = subprocess.run(cmd, input=json.dumps(_payload(event, tmp_path)), env=env, capture_output=True, text=True,
                       timeout=30)
    assert (r.returncode, r.stderr) == (0, ""), (r.returncode, r.stderr[-800:])
    ctx = json.loads(r.stdout).get("hookSpecificOutput", {}).get("additionalContext", "") if r.stdout.strip() else ""
    assert len(ctx) <= brief_ab.HOOK_CAP, len(ctx)
    if bad == "huge" and pathlib.Path(args[0]).name in ("brief-part.py", "wiki-topic.py"):
        assert len(ctx) > 3000, len(ctx)                # the cap check really saw a large output
