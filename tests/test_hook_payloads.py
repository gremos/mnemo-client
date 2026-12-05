"""Every UserPromptSubmit hook, fed the payloads it really receives (tests/payloads/): machine prompts (subagent
hand-backs, task notifications) get no pointer and log no correction; a typed prompt gets both. 101, 14 days to
2026-12-05: 22 of 90 detected corrections were hand-backs or task notifications."""
import json
import pathlib

import pytest

from test_headless import _run, _server
from test_wiki_ab import TITLES, _pages

PAYLOADS = pathlib.Path(__file__).parent / "payloads"
MACHINE = ["handback.json", "task_notification.json"]


def _setup(tmp_path, port):
    (tmp_path / ".mnemo.env").write_text(f"MNEMO_BASE_URL=http://127.0.0.1:{port}\nMNEMO_HOOK_KEY=k\n")
    (tmp_path / "pd").mkdir()
    (tmp_path / "pd" / "wiki-map.json").write_text(json.dumps(_pages(TITLES)))


@pytest.mark.parametrize("name", MACHINE + ["typed.json"])
def test_prompt_hooks_on_real_payloads(tmp_path, name):
    payload = json.loads((PAYLOADS / name).read_text())
    hits = []
    srv = _server(hits)
    _setup(tmp_path, srv.server_port)
    try:
        out = _run("wiki-topic.py", tmp_path, payload, "cli")
        pointer = json.loads(out)["hookSpecificOutput"]["additionalContext"] if out.strip() else ""
        _run("track-correction.py", tmp_path, payload, "cli")
    finally:
        srv.shutdown()
    corrections = [h for h in hits if "log_user_correction" in h]
    if name in MACHINE:
        assert pointer == "" and corrections == [], (pointer, hits)
    else:
        assert "Telephony — 3CX PBX" in pointer and len(corrections) == 1, (pointer, hits)
