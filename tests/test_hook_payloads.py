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


def _transcript(path, *records):
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(path)


INTERRUPT = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]}}
TOOL_INTERRUPT = {"type": "user", "message": {"role": "user", "content": [
    {"type": "text", "text": "[Request interrupted by user for tool use]"}]}}
TOOL_RESULT = {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]}}
ASSISTANT = {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "working"}]}}


@pytest.mark.parametrize("records,logged", [
    ([ASSISTANT, INTERRUPT], 1),                                   # the prompt right after an interrupt
    ([ASSISTANT, TOOL_RESULT, TOOL_INTERRUPT], 1),                 # interrupted during a tool call
    ([ASSISTANT, INTERRUPT, {"type": "user", "message": {"content": "use the other file"}}], 1),  # prompt already written
    ([INTERRUPT, {"type": "user", "message": {"content": "ok"}}, ASSISTANT], 0),   # an earlier turn was interrupted
    ([ASSISTANT, INTERRUPT, {"type": "user", "isMeta": True, "message": {"content": "<local-command-stdout>x"}}], 1),
    ([ASSISTANT], 0),
])
def test_prompt_after_interrupt_is_a_correction(tmp_path, records, logged, prompt="use the other file"):
    """101, judge-labelled sessions: the prompt after an interrupt was a correction 30% of the time (36/120) vs 8%
    otherwise, and the word detector caught 1 of those 36; laptop 16/56 vs 12%, 0 caught."""
    hits = []
    srv = _server(hits)
    _setup(tmp_path, srv.server_port)
    payload = {**json.loads((PAYLOADS / "typed.json").read_text()), "prompt": prompt,
               "transcript_path": _transcript(tmp_path / "t.jsonl", *records)}
    try:
        _run("track-correction.py", tmp_path, payload, "cli")
    finally:
        srv.shutdown()
    assert len([h for h in hits if "log_user_correction" in h]) == logged, hits


@pytest.mark.parametrize("records", [
    [ASSISTANT, INTERRUPT, {"type": "attachment"}, {"type": "file-history-snapshot"}, "x" * 300_000],
])
def test_interrupt_behind_other_records(tmp_path, records):
    """Real transcripts put attachments, snapshots and api-request blobs between the marker and the prompt."""
    recs = [r if isinstance(r, dict) else {"type": "api-request-blob", "data": r} for r in records]
    test_prompt_after_interrupt_is_a_correction(_sub(tmp_path, "far"), recs, 0)   # marker beyond 256 KB: a miss
    test_prompt_after_interrupt_is_a_correction(_sub(tmp_path, "near"), recs[:-1], 1)


def test_slash_command_after_interrupt_is_not_a_correction(tmp_path):
    test_prompt_after_interrupt_is_a_correction(tmp_path, [ASSISTANT, INTERRUPT], 0, prompt="/compact")


def test_malformed_records_fail_quietly(tmp_path):
    bad = [{"type": "user", "message": "str"}, {"type": "user", "message": {"content": [{"type": "text", "text": None}]}}]
    for i, rec in enumerate(bad):
        test_prompt_after_interrupt_is_a_correction(_sub(tmp_path, str(i)), [ASSISTANT, INTERRUPT, rec], 0)


def _sub(tmp_path, name):
    (tmp_path / name).mkdir()
    return tmp_path / name
