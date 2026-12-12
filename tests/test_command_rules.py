"""Command rules: corrections turned into static checks on Bash commands (owner + council 2026-12-12).

The engine ships in this public plugin; the rules (fleet hosts, paths) live in a private JSON file the profile points
at, so these tests use sanitized fixtures only. A rule warns in context (v2.2: no silent blocks) or, when its severity
is `ask`, asks the user for permission; a rule only fires inside its `when` context."""
import importlib.util
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("guard", ROOT / "guard-action.py")
G = importlib.util.module_from_spec(spec)
spec.loader.exec_module(G)

RULES = [
    {"id": "compose-bare-up", "lesson_id": "L1", "enabled": True, "severity": "warn",
     "pattern": r"docker compose up -d\s*($|[;&|'\"])", "when": {"command_regex": "prodhost"},
     "message": "Restart only the app services: docker compose up -d api scheduler."},
    {"id": "stash-in-worktree", "lesson_id": "L2", "enabled": True, "severity": "ask",
     "pattern": r"\bgit\s+stash\b(?!\s+(list|show)\b)", "when": {"in_worktree": True},
     "message": "The stash list is shared across worktrees; use a temporary WIP commit instead."},
    {"id": "off", "lesson_id": "L3", "enabled": False, "severity": "warn", "pattern": "echo", "when": {},
     "message": "disabled rule"},
]


def test_a_rule_fires_only_inside_its_context():
    hit = G.match_rules("ssh prodhost 'cd /srv/app && docker compose up -d'", "/tmp", RULES, worktree=False)
    assert [r["id"] for r in hit] == ["compose-bare-up"]
    assert G.match_rules("docker compose up -d", "/tmp", RULES, worktree=False) == []          # other host
    assert G.match_rules("ssh prodhost 'docker compose up -d api scheduler'", "/tmp", RULES, worktree=False) == []


def test_worktree_context_and_disabled_rules():
    assert [r["id"] for r in G.match_rules("git stash pop", "/w", RULES, worktree=True)] == ["stash-in-worktree"]
    assert G.match_rules("git stash pop", "/w", RULES, worktree=False) == []
    assert G.match_rules("git stash list", "/w", RULES, worktree=True) == []
    assert G.match_rules("echo hi", "/w", RULES, worktree=False) == []                         # disabled


def _hook(tmp_path, command, rules=RULES, cwd="/tmp"):
    f = tmp_path / "rules.json"
    f.write_text(json.dumps(rules))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "MNEMO_COMMAND_RULES": str(f)}
    r = subprocess.run([sys.executable, str(ROOT / "guard-action.py")], env=env, capture_output=True, text=True,
                       input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}))
    return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None


def test_warn_adds_context_with_the_rule_id_and_fix(tmp_path):
    out = _hook(tmp_path, "ssh prodhost 'docker compose up -d'")
    assert "permissionDecision" not in out
    assert "[rule compose-bare-up]" in out["additionalContext"] and "api scheduler" in out["additionalContext"]


def test_ask_rule_asks_with_its_reason(tmp_path):
    wt = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    subprocess.run(["git", "-C", str(wt), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
                    "--allow-empty", "-m", "x"], check=True)
    subprocess.run(["git", "-C", str(wt), "worktree", "add", "-q", str(tmp_path / "wt")], check=True)
    out = _hook(tmp_path, "git stash pop", cwd=str(tmp_path / "wt"))
    assert out["permissionDecision"] == "ask" and "[rule stash-in-worktree]" in out["permissionDecisionReason"]
    assert _hook(tmp_path, "git stash pop", cwd=str(wt)) is None                                  # main checkout


def test_no_rules_file_or_a_broken_one_is_silent(tmp_path):
    assert _hook(tmp_path, "ssh prodhost 'docker compose up -d'", rules="not a list") is None
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "MNEMO_COMMAND_RULES": str(tmp_path / "missing.json")}
    r = subprocess.run([sys.executable, str(ROOT / "guard-action.py")], env=env, capture_output=True, text=True,
                       input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}))
    assert r.returncode == 0 and not r.stdout.strip()


def test_catastrophic_guard_still_wins(tmp_path):
    out = _hook(tmp_path, "rm -rf / ; ssh prodhost 'docker compose up -d'")
    assert "catastrophic" in out["additionalContext"]


def test_replay_counts_matches_and_exposure_without_running_anything(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import replay_rules
    t = tmp_path / "s.jsonl"
    rows = [("a1", "/srv/x", "ssh prodhost 'docker compose up -d'"), ("a1", "/srv/x", "docker compose up -d"),
            ("b2", "/r/.claude/worktrees/t", "git stash pop"), ("c3", "/srv/x", "ssh prodhost 'docker compose up -d'")]
    t.write_text("\n".join(json.dumps({"type": "assistant", "sessionId": s, "cwd": c, "message": {"content": [
        {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}]}}) for s, c, cmd in rows))
    res = replay_rules.replay(RULES, [str(t)], exclude={"c3"})
    assert res["calls"] == 3
    assert len(res["rules"]["compose-bare-up"]["matches"]) == 1 and res["rules"]["compose-bare-up"]["exposure"] == 2
    assert len(res["rules"]["stash-in-worktree"]["matches"]) == 1


def test_heredoc_bodies_are_text_not_commands():
    cmd = "cat > /tmp/x.md <<'EOF'\nssh prodhost 'docker compose up -d'\nEOF\necho done"
    assert G.strip_heredocs(cmd) == "cat > /tmp/x.md <<'EOF'\necho done"
    assert G.match_rules(cmd, "/tmp", RULES, worktree=False) == []


def test_unless_regex_excludes_a_context():
    rule = dict(RULES[0], when={"command_regex": "prodhost", "unless_regex": r"\bsed\b"})
    assert G.match_rules("sed -i 's|x|ssh prodhost docker compose up -d|' f", "/", [rule], worktree=False) == []


def test_heredocs_fed_to_a_shell_or_database_are_still_commands():
    assert G.check_catastrophic("psql -U x <<SQL\nDROP DATABASE prod;\nSQL") is not None
    assert G.check_catastrophic("ssh host bash <<'EOF'\nrm -rf ~\nEOF") is not None
    assert G.match_rules("ssh prodhost bash <<'EOF'\ndocker compose up -d\nEOF", "/", RULES, worktree=False)
    assert G.strip_heredocs("python3 - <<'PY'\nprint('docker compose up -d')\nPY") == "python3 - <<'PY'"


def test_malformed_rules_never_crash(tmp_path):
    bad = [{"enabled": True, "pattern": 5}, {"enabled": True, "pattern": "x", "when": "nope"}, "str",
           {"enabled": True, "pattern": "docker", "id": None, "when": {"command_regex": 7}}]
    assert _hook(tmp_path, "docker compose up -d", rules=bad) is None


def test_long_or_unterminated_heredocs_stay_fast():
    import time
    t0 = time.time()
    G.strip_heredocs("<<EOF\n" * 8000)
    G.match_rules("cat <<EOF\n" * 8000, "/", RULES, worktree=False)
    assert time.time() - t0 < 1.0
