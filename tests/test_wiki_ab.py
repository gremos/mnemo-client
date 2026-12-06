"""Wiki map (local index.md) + topic pointer (knowledge-delivery ticket 10, ADR-0011)."""
import json
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import wiki_ab  # noqa: E402

TITLES = ["Endpoint Management — Intune / Microsoft Defender", "Telephony — 3CX PBX", "Coherence Layer",
          "CRM Reconciliation", "Jira → ADO Bridge (org-weu-02-jira-ado-func)", "Agora Pipeline Overview",
          "Agora Enrichers", "Infrastructure Overview", "Security Overview"]


def _pages(titles):
    return [{"id": f"x/p{i}", "title": t, "domain": "x", "path": f"/w/wiki/x/p{i}.md"} for i, t in enumerate(titles)]


def _run(script, home, payload, arm, extra_env=None):
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "MNEMO_WIKI_ARM": arm, "CLAUDE_PLUGIN_DATA": str(home / "pd"),
           **(extra_env or {})}
    r = subprocess.run([sys.executable, str(ROOT / script)], input=json.dumps(payload), env=env,
                       capture_output=True, text=True, timeout=30)
    return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout.strip() else ""


def test_arm_stable_spread_and_override(monkeypatch):
    monkeypatch.delenv("MNEMO_WIKI_ARM", raising=False)
    arms = [wiki_ab.arm(f"s-{i}") for i in range(300)]
    assert set(arms) == {"control", "map_topic"} and wiki_ab.arm("s-7") == wiki_ab.arm("s-7")
    assert 35 < arms.count("control") < 90
    monkeypatch.setenv("MNEMO_WIKI_ARM", "map")
    assert wiki_ab.arm("anything") == "map"


def test_topic_matching():
    pages = _pages(TITLES)
    m = lambda q: [p["title"] for p in wiki_ab.topic_matches(q, pages)]
    assert m("intune defender policy blocks the laptops") == [TITLES[0]]
    assert m("why is intune not enrolling the laptops?") == []          # one plain word: left to the map
    assert m("restart the 3cx trunk") == [TITLES[1]]
    assert m("the coherence layer flagged it") == []                    # single-concept title: left to the map
    assert m("run crm reconciliation for nace 4332") == [TITLES[3]]
    assert m("the jira ado sync failed") == [TITLES[4]]
    assert m("please fix the failing test in the overview page") == []
    assert m("refactor the security of the api") == []
    plesk = _pages(["Plesk / Postfix Operations (HOST01 / example.gr)", "agora-poc — AI Lead Generation Platform"])
    mp = lambda q: [p["title"] for p in wiki_ab.topic_matches(q, plesk)]
    assert mp("install the mnemo db on host01") == []                   # parenthetical code = qualifier
    assert mp("plesk on host01 rejects mail") == ["Plesk / Postfix Operations (HOST01 / example.gr)"]   # ... still counts as a title token
    assert mp("why cant tests merge on agora-poc?") == ["agora-poc — AI Lead Generation Platform"]  # leading code


def test_topic_matching_index_summary_hosts():
    pages = [{"id": "sql", "title": "SQL Estate after the 2026-10-03 Migration", "path": "/w/sql.md",
              "summary": "SYS03 SQL estate: SYS02 disk cap, indexes, backups"},
             {"id": "tf", "title": "Terraform Runbook", "path": "/w/tf.md", "summary": "SYS02 terraform phases"},
             {"id": "deploy", "title": "Host Deployment", "path": "/w/deploy.md", "summary": "host03/04 branches"},
             {"id": "a", "title": "A", "path": "/w/a.md", "summary": "notes (host01 / example.gr), ipv4 2026-10-06"},
             {"id": "b", "title": "B", "path": "/w/b.md", "summary": "xyz01 here"},
             {"id": "c", "title": "C", "path": "/w/c.md", "summary": "xyz01 there"},
             {"id": "d", "title": "D", "path": "/w/d.md", "summary": "xyz01 everywhere"}]
    m = lambda q: [p["id"] for p in wiki_ab.topic_matches(q, pages)]
    assert m("should I raise max server memory on SYS02?") == ["sql", "tf"]   # summary host, shared by 2 pages
    assert m("deploy to host03 once diffs pass") == ["deploy"]
    assert m("install the db on host01") == []                    # parenthetical = qualifier
    assert m("ipv4 address for 2026-10-06") == []                 # not host names
    assert m("restart xyz01") == []                               # in 3+ summaries: names no one page
    assert m("tempdb configuration on the sql vms") == []         # no host: left to the map


def test_index_summaries_both_link_forms(tmp_path):
    (tmp_path / "index.md").write_text("# W\n- [[a/b]] — obsidian form\n"
                                       "- [SQL Estate](/Platforms/SYS03/SQL-Estate) — SYS03 SQL estate: SYS02\n")
    assert wiki_ab.index_summaries(tmp_path) == {"a/b": "obsidian form",
                                                 "Platforms/SYS03/SQL-Estate": "SYS03 SQL estate: SYS02"}


def test_topic_hook_points_once_per_page(tmp_path):
    (tmp_path / "pd").mkdir()
    (tmp_path / "pd" / "wiki-map.json").write_text(json.dumps(_pages(TITLES)))
    p = {"session_id": "s", "prompt": "restart the 3cx trunk"}
    first = _run("wiki-topic.py", tmp_path, p, "map_topic")
    assert "Telephony — 3CX PBX" in first and "Read /w/wiki/x/p1.md" in first
    assert _run("wiki-topic.py", tmp_path, p, "map_topic") == ""          # once per session
    assert _run("wiki-topic.py", tmp_path, {**p, "session_id": "s2"}, "control") == ""   # other arms: nothing


def test_topic_hook_skips_agent_messages_and_task_notifications(tmp_path):
    """2026-10-15: on 101, 47 of 75 pointers fired on subagent hand-backs and task notifications; 1 of their 50
    pages was read. Only prompts a human typed get a pointer."""
    (tmp_path / "pd").mkdir()
    (tmp_path / "pd" / "wiki-map.json").write_text(json.dumps(_pages(TITLES)))
    # Payloads in the form the hook receives them (tests/payloads/); the transcript's "Another Claude session sent a
    # message:" form passed this test while hand-backs leaked (230 of 405 pointers on 101, 2026-11-28..12-05).
    payloads = pathlib.Path(__file__).parent / "payloads"
    for name in ("handback.json", "task_notification.json"):
        prompt = json.loads((payloads / name).read_text())["prompt"]
        assert _run("wiki-topic.py", tmp_path, {"session_id": "s", "prompt": prompt}, "map_topic") == ""
    assert "Telephony — 3CX PBX" in _run("wiki-topic.py", tmp_path, {"session_id": "s", "prompt": "restart the 3cx trunk"},
                                          "map_topic")                     # the page was not marked as pointed


def test_topic_hook_ignores_pasted_content(tmp_path):
    """Words inside a pasted block are someone else's text (logs, reports, transcripts), not the prompt's subject.
    101, 14 days: stripping them dropped 20 of 124 human-prompt pointers and 1 of their 41 reads."""
    (tmp_path / "pd").mkdir()
    (tmp_path / "pd" / "wiki-map.json").write_text(json.dumps(_pages(TITLES)))
    pasted = 'summarise this\n<pasted_content id="ab12">\nrestart the 3cx trunk\n</pasted_content id="ab12">\n'
    assert _run("wiki-topic.py", tmp_path, {"session_id": "s", "prompt": pasted}, "map_topic") == ""
    plain = "summarise this\n<pasted_content>\nrestart the 3cx trunk\n</pasted_content>\n"
    assert _run("wiki-topic.py", tmp_path, {"session_id": "s", "prompt": plain}, "map_topic") == ""
    typed = 'restart the 3cx trunk after this\n<pasted_content id="ab12">\nlog\n</pasted_content id="ab12">\n'
    assert "Telephony — 3CX PBX" in _run("wiki-topic.py", tmp_path, {"session_id": "s", "prompt": typed}, "map_topic")


def _local_wiki(root):
    (root / "wiki" / "platforms").mkdir(parents=True)
    (root / "wiki" / "platforms" / "sys01.md").write_text("---\ntags: [x]\n---\n# SYS01 — example.gr Mail Server\nbody\n")
    (root / "index.md").write_text("# XO Company Wiki\n_compiled_\n\n## platforms/\n- [[platforms/sys01]] — mail server\n")
    (root / ".wiki-commit").write_text("abcdef1234\n")


def test_local_source_map_and_pointer(tmp_path, monkeypatch):
    _local_wiki(tmp_path)
    monkeypatch.setattr(wiki_ab, "LOCAL_ROOT", tmp_path)
    pages = wiki_ab.local_pages(tmp_path)
    assert pages == [{"id": "platforms/sys01", "title": "SYS01 — example.gr Mail Server", "domain": "platforms",
                      "path": str(tmp_path / "wiki" / "platforms" / "sys01.md"), "summary": "mail server"}]
    block = wiki_ab.map_block(pages)
    assert "local copy at" in block and "@ abcdef12" in block and "## platforms/\n    - sys01 — mail server" in block
    assert "XO Company Wiki" not in block                                  # index title/subtitle dropped
    hits = wiki_ab.topic_matches("check health of sys01", pages)
    assert "Read " + str(tmp_path / "wiki" / "platforms" / "sys01.md") in wiki_ab.pointer_text(hits)


def test_brief_uses_local_copy_without_server(tmp_path):
    _local_wiki(tmp_path / "xo-wiki")
    env = {"MNEMO_WIKI_DIR": str(tmp_path / "xo-wiki")}
    start = {"session_id": "t", "cwd": str(tmp_path), "source": "startup"}
    out = _run("wiki-map.py", tmp_path, start, "map_topic", extra_env=env)   # no server, no key
    assert out.startswith("[wiki]") and "local copy at" in out and "- sys01 — mail server" in out
    assert _run("wiki-map.py", tmp_path, {**start, "source": "compact"}, "map_topic", extra_env=env) == out
    assert _run("wiki-map.py", tmp_path, start, "control", extra_env=env) == ""
    assert _run("load-context.py", tmp_path, start, "map_topic", extra_env=env) == ""   # no duplicate map
    assert _run("wiki-map.py", tmp_path, start, "map_topic", extra_env={"MNEMO_WIKI_DIR": str(tmp_path / "none")}) == ""
    topic = {"session_id": "t", "prompt": "is sys01 healthy?"}
    assert "Read " + str(tmp_path / "xo-wiki" / "wiki" / "platforms" / "sys01.md") in \
        _run("wiki-topic.py", tmp_path, topic, "map_topic", extra_env=env)


def test_personal_wiki_for_personal_sessions_never_mixed(tmp_path):
    _local_wiki(tmp_path / "xo-wiki")
    pw = tmp_path / "pwiki"; (pw / "wiki" / "projects").mkdir(parents=True)
    (pw / "wiki" / "projects" / "newsbeast.md").write_text("# Newsbeast\nbody\n")
    (pw / "index.md").write_text("# Personal Wiki\n- [[projects/newsbeast]] — Newsbeast perf\n")
    env = {"MNEMO_WIKI_DIR": str(tmp_path / "xo-wiki"), "MNEMO_PERSONAL_WIKI_DIR": str(pw),
           "MNEMO_PERSONAL_CODE_DIR": str(tmp_path / "Personal")}
    personal = {"session_id": "t", "cwd": str(tmp_path / "Personal" / "Newsbeast"), "source": "startup"}
    team = {**personal, "cwd": str(tmp_path / "XO" / "agora")}
    p = _run("wiki-map.py", tmp_path, personal, "map_topic", extra_env=env)
    t = _run("wiki-map.py", tmp_path, team, "map_topic", extra_env=env)
    assert "personal wiki" in p and "- projects/newsbeast — Newsbeast perf" in p and "sys01" not in p
    assert "team wiki" in t and "- sys01 — mail server" in t and "newsbeast" not in t
    # separate caches: a team-session pointer still works after a personal session started
    q = _run("wiki-topic.py", tmp_path, {"session_id": "t2", "cwd": str(tmp_path / "XO" / "agora"),
                                          "prompt": "is sys01 healthy?"}, "map_topic", extra_env=env)
    assert "sys01.md" in q


def test_hook_texts_keep_the_contract_the_mnemo_audits_read(tmp_path, monkeypatch):
    """Mnemo scripts/replay/harvest.py (weekly wiki A/B) and scripts/audit/delivery.py parse these texts with the
    regexes below. A rewording here silently zeroes the A/B readout (2.5.3 did, unnoticed 18 days): change both."""
    import re
    _local_wiki(tmp_path)
    hits = [{"title": "SYS01", "path": str(tmp_path / "wiki" / "platforms" / "sys01.md")}]
    assert re.search(r"\[wiki\] Relevant (?:team )?wiki page", wiki_ab.pointer_text(hits))
    assert re.search(r"Wiki map \((?:team|personal) wiki", wiki_ab.local_map_block(tmp_path))
    monkeypatch.setattr(wiki_ab, "PERSONAL_ROOT", tmp_path)
    assert re.search(r"Wiki map \((?:team|personal) wiki", wiki_ab.local_map_block(tmp_path))


def _big_index(root, pages=150, summary=230):
    lines = ["# XO Company Wiki", "_compiled_", ""]
    for sec in ("Products/", "Platforms/", "Operations/"):
        lines.append(f"## {sec} — what lives here")
        for i in range(pages // 3):
            pid = f"{sec}Agora/Some-Long-Descriptive-Page-Name-{i:03d}"
            lines.append(f"- [Some Long Descriptive Page Name {i}](/{pid}) — " + ("detail " * 40)[:summary])
    root.mkdir(parents=True, exist_ok=True)
    (root / "index.md").write_text("\n".join(lines) + "\n")


def test_map_fits_one_hook_and_keeps_every_page(tmp_path):
    _big_index(tmp_path, pages=180)                         # ~48 KB index (team wiki: 40 KB, 140 pages, 2026-11-27)
    assert len((tmp_path / "index.md").read_text()) > 35000
    block = wiki_ab.local_map_block(tmp_path)
    assert len(block) <= wiki_ab.MAP_CHARS < 9800           # under Claude Code's 10k per-hook cap
    for sec in ("Products", "Platforms", "Operations"):
        assert f"## {sec}/" in block
        for i in range(60):
            assert f"Some-Long-Descriptive-Page-Name-{i:03d}" in block           # every page, folder-relative
    assert "    Agora/: Some-Long-Descriptive-Page-Name-000 · Some-Long-Descriptive-Page-Name-001" in block
    assert "index.md" in block and str(tmp_path) in block   # where the full summaries are
    assert "more pages" not in block


def test_map_summaries_shrink_before_pages_go(tmp_path):
    _big_index(tmp_path, pages=30, summary=230)             # small wiki: room for summaries
    block = wiki_ab.local_map_block(tmp_path)
    assert "— detail detail" in block and len(block) <= wiki_ab.MAP_CHARS


def test_map_overflow_names_the_cut(tmp_path):
    _big_index(tmp_path, pages=600)                         # names alone exceed the budget
    block = wiki_ab.local_map_block(tmp_path)
    assert len(block) <= wiki_ab.MAP_CHARS
    assert "more pages" in block and "index.md" in block


def test_map_table_index_personal_form(tmp_path):
    (tmp_path / "index.md").write_text("# Personal\n\n## Projects\n| Page | Description | Updated |\n|---|---|---|\n"
                                       "| [[projects/mnemo]] | memory server | 2026-10-25 |\n")
    block = wiki_ab.local_map_block(tmp_path)
    assert "## Projects\n    - projects/mnemo — memory server" in block and "| Page |" not in block   # path kept


def test_map_every_link_on_a_line_and_paths_resolve(tmp_path):
    (tmp_path / "index.md").write_text("## Platforms/\n- [Mail](/Platforms/Mail) · [HOST01](/Platforms/Mail/HOST01) — mail\n"
                                       "## Projects\n- [[projects/x]] — x\n")
    block = wiki_ab.local_map_block(tmp_path)
    assert "- Mail — mail" in block and "- Mail/HOST01" in block          # second link kept
    assert "- projects/x — x" in block                                   # non-folder heading: full id = wiki/projects/x.md


def test_map_title_with_dash_keeps_the_real_summary(tmp_path):
    (tmp_path / "index.md").write_text("## Platforms/\n- [SYS01 — mail](/Platforms/sys01) — the summary\n")
    assert "- sys01 — the summary" in wiki_ab.local_map_block(tmp_path)


# Mid-session map refresh (2.6.9): a session's map is fixed at SessionStart, while the wiki is recompiled daily
# (team copy re-shipped 08:10) and by /mnemo:distill. The topic hook reports index.md changes once, as a delta.
def _bump(root, text):
    idx = root / "index.md"
    st = idx.stat()
    idx.write_text(text)
    os.utime(idx, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))        # a real recompile always moves mtime


def test_map_changes_reported_once_as_a_delta(tmp_path):
    root = tmp_path / "xo-wiki"
    _local_wiki(root)
    env = {"MNEMO_WIKI_DIR": str(root)}
    start = {"session_id": "r", "cwd": str(tmp_path), "source": "startup"}
    assert _run("wiki-map.py", tmp_path, start, "map_topic", extra_env=env).startswith("[wiki]")
    prompt = {"session_id": "r", "cwd": str(tmp_path), "prompt": "carry on"}
    assert _run("wiki-topic.py", tmp_path, prompt, "map_topic", extra_env=env) == ""          # unchanged: nothing
    (root / "wiki" / "platforms" / "sys02.md").write_text("# SYS02 SQL Host\nbody\n")
    _bump(root, "# XO Company Wiki\n\n## platforms/\n- [[platforms/sys01]] — mail server, now Premium SSD\n"
                "- [[platforms/sys02]] — SQL host " + "x" * 300 + "\n")
    out = _run("wiki-topic.py", tmp_path, prompt, "map_topic", extra_env=env)
    assert out.startswith("[wiki] Wiki changes since this session's map")
    assert "- sys01 — mail server, now Premium SSD" in out and "- sys02 — SQL host " + "x" * 300 in out   # full summary
    assert "Removed" not in out
    assert _run("wiki-topic.py", tmp_path, prompt, "map_topic", extra_env=env) == ""          # once per change
    assert "[wiki] Wiki map" not in out and "Wiki map (team" not in out    # Mnemo audits count only real maps
    _bump(root, "# XO Company Wiki\n\n## platforms/\n- [[platforms/sys02]] — SQL host " + "x" * 300 + "\n")
    out = _run("wiki-topic.py", tmp_path, prompt, "map_topic", extra_env=env)
    assert "Removed from the map: platforms/sys01" in out and "sys02" not in out


def test_map_refresh_feeds_the_topic_pointer(tmp_path):
    root = tmp_path / "xo-wiki"
    _local_wiki(root)
    env = {"MNEMO_WIKI_DIR": str(root)}
    _run("wiki-map.py", tmp_path, {"session_id": "r", "cwd": str(tmp_path), "source": "startup"}, "map_topic", extra_env=env)
    (root / "wiki" / "platforms" / "sys02.md").write_text("# SYS02 SQL Host\nbody\n")
    _bump(root, (root / "index.md").read_text() + "- [[platforms/sys02]] — SQL host\n")
    out = _run("wiki-topic.py", tmp_path, {"session_id": "r", "cwd": str(tmp_path), "prompt": "is sys02 full?"},
               "map_topic", extra_env=env)
    assert "- sys02 — SQL host" in out and "Read " + str(root / "wiki" / "platforms" / "sys02.md") in out


def test_map_refresh_arms_and_skips(tmp_path):
    root = tmp_path / "xo-wiki"
    _local_wiki(root)
    env = {"MNEMO_WIKI_DIR": str(root)}
    for sid, arm in (("m", "map"), ("c", "control"), ("old", "map_topic")):
        if sid != "old":                                   # "old": session started before 2.6.9, no snapshot
            _run("wiki-map.py", tmp_path, {"session_id": sid, "cwd": str(tmp_path), "source": "startup"}, arm, extra_env=env)
    _bump(root, (root / "index.md").read_text() + "- [[platforms/sys02]] — SQL host\n")
    p = lambda sid, prompt="carry on": {"session_id": sid, "cwd": str(tmp_path), "prompt": prompt}
    assert _run("wiki-topic.py", tmp_path, p("c"), "control", extra_env=env) == ""
    assert _run("wiki-topic.py", tmp_path, p("old"), "map_topic", extra_env=env) == ""
    assert _run("wiki-topic.py", tmp_path, p("m", "<task-notification>done</task-notification>"), "map", extra_env=env) == ""
    assert "- sys02 — SQL host" in _run("wiki-topic.py", tmp_path, p("m"), "map", extra_env=env)   # map arm too


def test_map_delta_fits_one_hook(tmp_path):
    root = tmp_path / "w"
    _big_index(root, pages=30)
    wiki_ab.save_snapshot("s", root)
    _big_index(root, pages=300, summary=400)
    os.utime(root / "index.md", ns=(0, (root / "index.md").stat().st_mtime_ns + 10**9))
    out = wiki_ab.map_changes("s")
    assert len(out) <= wiki_ab.MAP_CHARS and "more changed pages in" in out


def test_map_delta_with_mass_removal_fits_one_hook(tmp_path):
    root = tmp_path / "w"
    _big_index(root, pages=300)
    wiki_ab.save_snapshot("s", root)
    _big_index(root, pages=3)                              # a re-shelve: hundreds of old ids gone
    os.utime(root / "index.md", ns=(0, (root / "index.md").stat().st_mtime_ns + 10**9))
    out = wiki_ab.map_changes("s")
    assert len(out) <= wiki_ab.MAP_CHARS and "removed in all)" in out


def test_removal_only_change_refreshes_the_topic_cache(tmp_path):
    root = tmp_path / "xo-wiki"
    _local_wiki(root)
    env = {"MNEMO_WIKI_DIR": str(root)}
    _run("wiki-map.py", tmp_path, {"session_id": "r", "cwd": str(tmp_path), "source": "startup"}, "map_topic", extra_env=env)
    (root / "wiki" / "platforms" / "sys01.md").unlink()
    _bump(root, "# XO Company Wiki\n\n## platforms/\n")
    out = _run("wiki-topic.py", tmp_path, {"session_id": "r", "cwd": str(tmp_path), "prompt": "is sys01 healthy?"},
               "map_topic", extra_env=env)
    assert "Removed from the map: platforms/sys01" in out and "Read " not in out     # no pointer to a deleted page


def test_corrupt_snapshot_stays_silent(tmp_path):
    root = tmp_path / "xo-wiki"
    _local_wiki(root)
    env = {"MNEMO_WIKI_DIR": str(root)}
    snap = tmp_path / "pd" / "wiki-map-state" / "r.json"
    snap.parent.mkdir(parents=True)
    for bad in ('{"root": "%s", "sig": [0, 0], "rows": [["a"]]}' % root, '{"root": 1}', "[]", "{tru"):
        snap.write_text(bad)
        r = subprocess.run([sys.executable, str(ROOT / "wiki-topic.py")], capture_output=True, text=True, timeout=30,
                           input=json.dumps({"session_id": "r", "cwd": str(tmp_path), "prompt": "carry on"}),
                           env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "MNEMO_WIKI_ARM": "map_topic",
                                "CLAUDE_PLUGIN_DATA": str(tmp_path / "pd"), **env})
        assert (r.returncode, r.stdout, r.stderr) == (0, "", ""), bad


def test_delta_plus_pointer_stays_under_the_hook_cap(tmp_path):
    root = tmp_path / "xo-wiki"
    _big_index(root, pages=30)
    (root / "wiki" / "platforms").mkdir(parents=True)
    (root / "wiki" / "platforms" / "sys01.md").write_text("# SYS01 — example.gr Mail Server " + "x" * 300 + "\n")
    env = {"MNEMO_WIKI_DIR": str(root)}
    _run("wiki-map.py", tmp_path, {"session_id": "r", "cwd": str(tmp_path), "source": "startup"}, "map_topic", extra_env=env)
    _big_index(root, pages=300, summary=400)
    _bump(root, (root / "index.md").read_text() + "## platforms/\n- [[platforms/sys01]] — mail server\n")
    out = _run("wiki-topic.py", tmp_path, {"session_id": "r", "cwd": str(tmp_path), "prompt": "is sys01 healthy?"},
               "map_topic", extra_env=env)
    import brief_ab
    assert out.startswith("[wiki] Relevant") and "sys01.md" in out and "Wiki changes since" in out
    assert len(out) <= brief_ab.HOOK_CAP
