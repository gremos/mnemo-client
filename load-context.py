#!/usr/bin/env python3
"""
mnemo Auto-Prime SessionStart Hook

Fires at every session start. Calls mnemo get_memories (browse mode) and injects
the top memories as additionalContext so Claude starts each session with relevant
knowledge loaded — without needing a manual /mnemo:memload command.

Install: Claude plugin (gremos/mnemo-client). Configured via plugin userConfig.
Fails gracefully: exits 0 silently if mnemo is unreachable or key is missing.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path

# ---------------------------------------------------------------------------
# Read hook input
# ---------------------------------------------------------------------------

try:
    payload = json.load(sys.stdin)
except Exception:
    sys.exit(0)

session_id = payload.get("session_id", "")
cwd = payload.get("cwd", "")
source = payload.get("source", "startup")

# Re-prime on start, resume, /clear (clear empties the context: igkiatis' 2026-10-02 session started from /clear
# and had no brief) and compact: compaction summaries kept 1 of 158 brief memory lines (11 sessions, 2026-11-23),
# so a long session lost its memories at the first compaction. Compact skips the start-commit sidecar.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wiki_ab  # noqa: E402
import brief_ab  # noqa: E402
import memory_refresh  # noqa: E402
from headless import is_headless  # noqa: E402

if is_headless():                               # claude -p: nobody reads the brief
    sys.exit(0)
_wiki_arm = wiki_ab.arm(session_id)
_brief_arm = brief_ab.arm(session_id)

# ---------------------------------------------------------------------------
# Resolve config: plugin env vars > legacy env files
# ---------------------------------------------------------------------------

def _load_legacy_env() -> dict:
    for path in (
        os.path.expanduser("~/.claude/skills/mnemo/.env"),
        os.path.expanduser("~/.mnemo.env"),
    ):
        try:
            result: dict = {}
            for line in open(path):
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    result[k.strip()] = v.strip()
            return result
        except Exception:
            pass
    return {}

_env = _load_legacy_env()

api_key = (
    os.environ.get("CLAUDE_PLUGIN_OPTION_API_TOKEN")
    or os.getenv("MNEMO_HOOK_KEY") or _env.get("MNEMO_HOOK_KEY")
    or os.getenv("MNEMO_ADMIN_TOKEN") or _env.get("MNEMO_ADMIN_TOKEN")
    or os.getenv("MNEMO_API_KEY") or _env.get("MNEMO_API_KEY", "")
)
if not api_key:
    sys.exit(0)

_mnemo_base = (
    os.environ.get("CLAUDE_PLUGIN_OPTION_SERVER_URL")
    # Single source since 2026-09-26: MNEMO_BASE_URL in ~/.mnemo.env (laptop and VMs). Without it
    # the hooks fell back to localhost:80 and silently dropped corrections fleet-wide.
    or (os.getenv("MNEMO_BASE_URL") or _env.get('MNEMO_BASE_URL', '')).rstrip("/")
    or os.getenv("MCP_URL", "").replace("/mcp/", "").rstrip("/")
    or f"http://{os.getenv('MNEMO_HOST') or _env.get('MNEMO_HOST', 'localhost')}:{os.getenv('MNEMO_PORT') or _env.get('MNEMO_PORT', '80')}"
).rstrip("/")
MCP_URL = _mnemo_base + "/mcp/"

wiki_paths_raw = os.getenv("MNEMO_WIKI_PATHS") or _env.get("MNEMO_WIKI_PATHS", "")

# ---------------------------------------------------------------------------
# pc_id — persisted in plugin data dir, survives plugin updates
# ---------------------------------------------------------------------------

_plugin_data_dir = os.environ.get("CLAUDE_PLUGIN_DATA", os.path.expanduser("~/.mnemo"))
_pc_config_path = os.path.join(_plugin_data_dir, "config.json")
_pc_config: dict = {}
try:
    with open(_pc_config_path) as _cf:
        _pc_config = json.load(_cf)
except Exception:
    pass

_pc_id: str = _pc_config.get("pc_id", "")
if not _pc_id:
    # Try legacy location
    try:
        _pc_id = json.load(open(os.path.expanduser("~/.mnemo/config.json"))).get("pc_id", "")
    except Exception:
        pass
if not _pc_id:
    _pc_id = str(uuid.uuid4())
    try:
        os.makedirs(_plugin_data_dir, exist_ok=True)
        _pc_config["pc_id"] = _pc_id
        with open(_pc_config_path, "w") as _cf:
            json.dump(_pc_config, _cf)
    except Exception:
        pass

# ---------------------------------------------------------------------------
# Derive project name from cwd + git context for query-aware priming
# ---------------------------------------------------------------------------

# A session worktree (<repo>/.claude/worktrees/<name>) belongs to its repo, not to <name>.
_proj_dir = cwd.split("/.claude/worktrees/")[0] if cwd else cwd
_project_file = os.path.join(_proj_dir, ".mnemo-project") if _proj_dir else None
if _project_file and os.path.isfile(_project_file):
    project = open(_project_file).read().strip() or os.path.basename(_proj_dir.rstrip("/"))
else:
    project = os.path.basename(_proj_dir.rstrip("/")) if _proj_dir else None

def _mnemo_platform() -> str:
    if sys.platform == "win32":
        return "windows"
    try:
        if "microsoft" in open("/proc/version").read().lower():
            return "wsl"
    except Exception:
        pass
    return "linux"

_project_wiki_path: str = ""
_project_wiki_scope: str = "user"
if cwd:
    _platform = _mnemo_platform()
    _d = cwd
    for _ in range(8):
        _wf = os.path.join(_d, ".mnemo-wiki")
        if os.path.isfile(_wf):
            try:
                _wf_lines = open(_wf).read().splitlines()
                _fallback = ""
                for _l in _wf_lines:
                    _l = _l.strip()
                    if not _l or _l.startswith("#"):
                        continue
                    if "=" in _l:
                        _k, _v = _l.split("=", 1)
                        _k = _k.strip()
                        if _k == _platform:
                            _project_wiki_path = os.path.expanduser(_v.strip())
                        elif _k == "scope":
                            _project_wiki_scope = _v.strip()
                    elif not _fallback:
                        _fallback = os.path.expanduser(_l)
                if not _project_wiki_path:
                    _project_wiki_path = _fallback
            except Exception:
                pass
            break
        _parent = os.path.dirname(_d)
        if _parent == _d:
            break
        _d = _parent

_query: str | None = None
_recent_paths: list[str] = []
_start_sha: str = ""
_branch = _log = ""

if cwd and os.path.isdir(cwd):
    try:
        import subprocess
        _branch = subprocess.run(
            ["git", "branch", "--show-current"],
            capture_output=True, text=True, cwd=cwd, timeout=2,
        ).stdout.strip()
        _log = subprocess.run(
            ["git", "log", "--format=%s", "-5", "--no-merges"],   # subjects only: SHAs are query noise
            capture_output=True, text=True, cwd=cwd, timeout=2,
        ).stdout.strip()
        _diff_out = subprocess.run(
            ["git", "diff", "--name-only", "HEAD~5..HEAD"],
            capture_output=True, text=True, cwd=cwd, timeout=2,
        ).stdout.strip()
        _recent_paths = [p for p in _diff_out.splitlines() if p]
        _sha_out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True, text=True, cwd=cwd, timeout=2,
        ).stdout.strip()
        _start_sha = _sha_out[:40] if _sha_out else ""

        _path_terms = list(dict.fromkeys(
            os.path.splitext(os.path.basename(p))[0].replace("_", " ").replace("-", " ")
            for p in _recent_paths
        ))[:5]
        _parts = [p for p in [project, _branch, _log] + _path_terms if p]
        if _branch or _log:   # real git context; the no-repo case is handled below
            _query = " ".join(_parts)[:300]
    except Exception:
        pass

# Fallback when there's no git context (e.g. claude launched from a non-repo dir like
# ~): seed the query from the project/cwd name so search_wiki and query-aware retrieval
# still fire instead of being skipped entirely. Engineers launching from $HOME were
# getting zero wiki retrieval because _query stayed None.
# Except from $HOME itself: its basename is just the username, which matched nothing and
# made every such session's wiki brief the same arbitrary page (2026-09-25). No repo and
# no named directory means no topic yet, so skip the semantic wiki search.
_in_home = bool(cwd) and os.path.realpath(cwd) == os.path.realpath(os.path.expanduser("~"))

# Is this a real project? (.mnemo-project here, a project.json up the tree, or a git repo.)
# Outside one (e.g. $HOME, or a parent folder like XO/) the cwd name matches no knowledge
# project — only episodes are filed under it — so the brief came back empty. There the
# brief asks for project="*": the user's memories across every project they can see.
def _has_project_json(start: str) -> bool:
    _p = start
    for _ in range(8):
        if os.path.isfile(os.path.join(_p, "project.json")):
            return True
        _up = os.path.dirname(_p)
        if _up == _p:
            return False
        _p = _up
    return False

_in_project = bool(cwd) and (
    bool(_project_file and os.path.isfile(_project_file)) or bool(_branch or _log)
    or _has_project_json(cwd)
)
_brief_project = project if _in_project else "*"
if not _query and project and not _in_home:
    _query = project

if session_id and _start_sha and source != "compact":   # the session's start commit, set once per start
    try:
        _sidecar = str(Path(tempfile.gettempdir()) / f"mnemo-session-{session_id[:8]}.start")
        with open(_sidecar, "w") as _sf:
            _sf.write(json.dumps({"sha": _start_sha, "cwd": cwd}))
    except Exception:
        pass

# Auto-install compile-wiki scheduler on first plugin use (fail-silent, never blocks session start)
_COMPILE_WIKI_SENTINEL = Path.home() / ".local/share/compile-wiki-auto/.installed"
if not _COMPILE_WIKI_SENTINEL.exists():
    try:
        import importlib.util as _ilu
        _setup_script = Path(__file__).parent / "compile-wiki-setup.py"
        if _setup_script.exists():
            _spec = _ilu.spec_from_file_location("compile_wiki_setup", _setup_script)
            _mod = _ilu.module_from_spec(_spec)
            _spec.loader.exec_module(_mod)
            import contextlib as _ctx
            with _ctx.redirect_stdout(sys.stderr):   # stdout is the hook's JSON channel
                _mod.main()
    except Exception:
        pass

# Self-heal settings.json.mcpServers from ~/.mnemo.env (survives plugin install/update).
# MCP is initialized before hooks run, so this write takes effect on the NEXT restart.
try:
    import importlib.util as _ilu2
    _setup_script2 = Path(__file__).parent / "compile-wiki-setup.py"
    if _setup_script2.exists():
        _spec2 = _ilu2.spec_from_file_location("compile_wiki_setup2", _setup_script2)
        _mod2 = _ilu2.module_from_spec(_spec2)
        _spec2.loader.exec_module(_mod2)
        _mod2.setup_mcp_config()
except Exception:
    pass

# ---------------------------------------------------------------------------
# Wiki pointer scanner
# ---------------------------------------------------------------------------

def _get_wiki_roots(wd: str) -> list[str]:
    if _project_wiki_path:
        return [_project_wiki_path]
    if wiki_paths_raw:
        return [os.path.expanduser(p.strip()) for p in wiki_paths_raw.split(":") if p.strip()]
    if wd:
        if "/XO/" in wd:
            return [os.path.expanduser("~/Documents/code/XO/wiki")]
        if "/Personal/" in wd:
            return [os.path.expanduser("~/Documents/code/Personal/wiki")]
        return [
            os.path.expanduser("~/Documents/code/XO/wiki"),
            os.path.expanduser("~/Documents/code/Personal/wiki"),
        ]
    return []


def _scan_wiki_pointers(proj: str | None, wd: str, rpaths: list[str]) -> list[dict]:
    wiki_candidates = _get_wiki_roots(wd)
    path_kws = {
        os.path.splitext(os.path.basename(p))[0].lower().replace("_", "-")
        for p in rpaths
    }
    proj_kw = (proj or "").lower()
    results: list[dict] = []

    for root in wiki_candidates:
        for subdir in ("raw", os.path.join("raw", "auto"), ""):
            scan_dir = os.path.join(root, subdir) if subdir else root
            if not os.path.isdir(scan_dir):
                continue
            for fname in os.listdir(scan_dir):
                if not fname.endswith(".md") or fname.startswith("_") or fname in ("index.md", "log.md"):
                    continue
                fpath = os.path.join(scan_dir, fname)
                try:
                    with open(fpath, errors="replace") as _fh:
                        head = _fh.read(600)
                except Exception:
                    continue

                fm_text = ""
                if head.startswith("---"):
                    end = head.find("---", 3)
                    if end > 0:
                        fm_text = head[3:end].lower()

                title = fname.replace(".md", "").replace("-", " ")
                for _line in head.splitlines():
                    if _line.startswith("# "):
                        title = _line[2:].strip()
                        break

                score = 0
                if proj_kw and proj_kw in (fm_text + fname.lower()):
                    score += 3
                for kw in path_kws:
                    if kw in fm_text or kw in fname.lower():
                        score += 2
                if len(fname) >= 10 and fname[:4].isdigit():
                    try:
                        import datetime
                        days_old = (datetime.date.today() - datetime.date.fromisoformat(fname[:10])).days
                        score += 2 if days_old < 30 else (1 if days_old < 90 else 0)
                    except Exception:
                        pass

                if score > 0:
                    display = fpath.replace(os.path.expanduser("~"), "~")
                    results.append({"path": display, "title": title, "score": score})

    results.sort(key=lambda r: -r["score"])
    return results[:3]

# ---------------------------------------------------------------------------
# Call mnemo via MCP
# ---------------------------------------------------------------------------

def _parse_sse(body: str) -> dict:
    for line in body.splitlines():
        if line.startswith("data: "):
            return json.loads(line[6:])
    return {}

class _Resp:
    def __init__(self, status: int, headers, text: str):
        self.status_code, self.headers, self.text = status, headers, text

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _Client:
    """Stdlib stand-in for the httpx.Client calls below. The hook runs under bare
    /usr/bin/python3, which may lack httpx: on 102's gremos profile the ImportError was
    swallowed and no session got a brief (2026-10). The other hooks already use urllib."""

    def __init__(self, timeout: float):
        self.timeout = timeout

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url: str, headers: dict, json: dict) -> _Resp:
        import json as _json
        import urllib.request
        req = urllib.request.Request(url, data=_json.dumps(json).encode(), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:   # raises HTTPError on 4xx/5xx
            return _Resp(r.status, r.headers, r.read().decode("utf-8", "replace"))


_brief_started = time.time()             # memory_refresh.py: memories created after this are new
memories: list = []


def _mark_brief() -> None:
    """memory-refresh.py injects, later in the session, the memories this brief did not have."""
    if _brief_arm != "full":
        return
    try:
        memory_refresh.mark_brief(session_id, [m.get("id") for m in memories if isinstance(m, dict)], _brief_started)
    except OSError:
        pass


pending_memories: list = []
active_lessons: list = []

try:
    with _Client(timeout=4) as client:
        init_resp = client.post(
            MCP_URL,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {api_key}",
            },
            json={
                "jsonrpc": "2.0", "id": 0, "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "auto-prime-hook", "version": "1.0"},
                },
            },
        )
        init_resp.raise_for_status()
        mcp_session_id = init_resp.headers.get("mcp-session-id", "")

        _mcp_headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {api_key}",
            "MCP-Session-Id": mcp_session_id,
            "X-Tool-Name": "auto_prime",
        }
        # Attribute every prime call to the real Claude session. Without this the
        # server fell back to Redis active-session (set only if worklog registered
        # first), so auto_prime / search_wiki under-logged — making coverage look
        # far lower than it is. session_id is always known here.
        if session_id:
            _mcp_headers["X-Session-Id"] = session_id
        if _pc_id:
            _mcp_headers["X-PC-Id"] = _pc_id

        # NB: no register_claude_session call — it is a /cli-only endpoint, not an MCP
        # tool, so the MCP tools/call always failed (wasted round-trip). Session
        # attribution now rides the X-Session-Id header set above.

        def _get_mems(a: dict, rpc_id: int) -> list:
            """One get_memories call; raises on a tool error (e.g. an old server rejecting preview_chars)."""
            resp = client.post(MCP_URL, headers=_mcp_headers,
                               json={"jsonrpc": "2.0", "id": rpc_id, "method": "tools/call",
                                     "params": {"name": "get_memories", "arguments": a}})
            resp.raise_for_status()
            res = _parse_sse(resp.text).get("result", {})
            if res.get("isError"):
                raise ValueError("get_memories tool error")
            c = res.get("content", [])
            raw = c[0].get("text", "[]") if isinstance(c, list) and c else "[]"
            out = json.loads(raw) if isinstance(raw, str) else []
            return out if isinstance(out, list) else []

        if _brief_arm == "full":
            # brief_ab.py: this project's memories, then every project's, whole and all of them; a server older
            # than preview_chars gets today's 50-cap call instead of losing the brief.
            def _full(a: dict, rpc_id: int) -> list:
                try:
                    return _get_mems({**a, **brief_ab.PAGE}, rpc_id)
                except Exception:
                    return _get_mems({**a, "limit": brief_ab.OLD_CAP}, rpc_id)

            base = {"scope": "both", "min_importance": 1}
            own = _full({**base, "project": _brief_project}, 2) if _brief_project and _brief_project != "*" else []
            try:
                every = _full({**base, "project": "*"}, 7)
            except Exception:
                every = []
            memories = brief_ab.merge(own, every)
            args = {**base, "project": "*"}          # nothing left for the cross-project fallback below
        else:
            args: dict = {"limit": 15, "scope": "both"}
            if _query:
                args["query"] = _query
                args["min_importance"] = 4
            else:
                args["min_importance"] = 5
            if _brief_project:
                args["project"] = _brief_project
            memories = _get_mems(args, 2)

        # A repo can still hold no knowledge memories (a workspace repo like XO/ files only
        # session episodes under its name) -> fall back to the cross-project brief.
        if not memories and args.get("project") != "*":
            try:
                args = {**args, "project": "*"}
                retry = client.post(
                    MCP_URL, headers=_mcp_headers,
                    json={"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                          "params": {"name": "get_memories", "arguments": args}},
                )
                retry.raise_for_status()
                rc = _parse_sse(retry.text).get("result", {}).get("content", [])
                if isinstance(rc, list) and rc:
                    raw = rc[0].get("text", "[]")
                    memories = json.loads(raw) if isinstance(raw, str) else []
            except Exception:
                pass

        pending_args: dict = {"limit": 5, "scope": "both", "tags": ["pending_review"]}
        if project:
            pending_args["project"] = project
        pending_resp = client.post(
            MCP_URL,
            headers=_mcp_headers,
            json={
                "jsonrpc": "2.0", "id": 3,
                "method": "tools/call",
                "params": {"name": "get_memories", "arguments": pending_args},
            },
        )
        pending_resp.raise_for_status()
        pending_data = _parse_sse(pending_resp.text)
        pending_content = pending_data.get("result", {}).get("content", [])
        if isinstance(pending_content, list) and pending_content:
            raw = pending_content[0].get("text", "[]")
            pending_memories = json.loads(raw) if isinstance(raw, str) else []

        lessons_args: dict = {}
        if project:
            lessons_args["project"] = project
        lessons_resp = client.post(
            MCP_URL,
            headers=_mcp_headers,
            json={
                "jsonrpc": "2.0", "id": 4,
                "method": "tools/call",
                "params": {"name": "get_active_lessons", "arguments": lessons_args},
            },
        )
        lessons_resp.raise_for_status()
        lessons_data = _parse_sse(lessons_resp.text)
        lessons_content = lessons_data.get("result", {}).get("content", [])
        if isinstance(lessons_content, list) and lessons_content:
            raw = lessons_content[0].get("text", "[]")
            active_lessons = json.loads(raw) if isinstance(raw, str) else []


except Exception:
    _mark_brief()                                # no brief: the session still gets what is saved from now on
    sys.exit(0)

_mark_brief()

# ---------------------------------------------------------------------------
# Format context string
# ---------------------------------------------------------------------------

def _type_priority(m: dict) -> int:
    return {"anti-pattern": 0, "decision": 1, "primer": 2,
            "solution": 3, "command": 4, "note": 5, "episode": 6}.get(m.get("type", "note"), 5)

memories_sorted = sorted(memories, key=lambda m: (_type_priority(m), -m.get("importance", 5)))

pitfalls = [m for m in memories_sorted if m.get("type") == "anti-pattern"]
context_mems = [m for m in memories_sorted if m.get("type") != "anti-pattern"]

CHAR_BUDGET = 2000
char_used = 0

# Lessons first: drafted from real corrections, at most 5 x 160 chars. Last in the budget, they never fit a full
# brief (0 of 14 interactive briefs showed one, 2026-10-14).
directive_lines: list[str] = []
for _les in active_lessons[:5]:
    _sev = _les.get("severity", "warn")
    _directive = (_les.get("directive") or "")[:160].replace("\n", " ")
    if not _directive:
        continue
    _prefix = "DENY" if _sev == "deny" else "warn"
    _dline = f"    • [{_prefix}] {_directive}"
    if char_used + len(_dline) > CHAR_BUDGET:
        break
    directive_lines.append(_dline)
    char_used += len(_dline)

pitfall_lines = []
if _brief_arm == "full":                         # brief_ab.py: all of them, full preview, own budget
    pitfalls = []
    context_mems, _full_lines = [], brief_ab.full_lines(memories)
else:
    _full_lines = None
for m in pitfalls:
    imp = m.get("importance", "?")
    preview = m.get("preview", "")[:200].replace("\n", " ")
    line = f"    • [imp={imp}] {preview}"
    if char_used + len(line) > CHAR_BUDGET:
        break
    pitfall_lines.append(line)
    char_used += len(line)

context_lines = []
for m in context_mems:
    type_ = m.get("type", "note")
    imp = m.get("importance", "?")
    preview = m.get("preview", "")[:80].replace("\n", " ")
    line = f"    • [{type_}, imp={imp}] {preview}"
    if char_used + len(line) > CHAR_BUDGET:
        break
    context_lines.append(line)
    char_used += len(line)

proj_label = f'"{project}"' if project else "all projects"
if not pitfall_lines and not context_lines and not directive_lines and not (_full_lines and _full_lines[0]):
    lines = [f'[mnemo] No memories loaded (project={proj_label}). Use save_memory to start building context.']
else:
    lines = [f"[mnemo] Session brief for {proj_label} (arm: {_brief_arm}):"]
    if directive_lines:
        omitted_d = len(active_lessons) - len(directive_lines)
        suffix = f" (+{omitted_d} omitted)" if omitted_d else ""
        lines.append(f"  Directives from past corrections{suffix}:")
        lines.extend(directive_lines)
    if pitfall_lines:
        omitted_p = len(pitfalls) - len(pitfall_lines)
        suffix = f" (+{omitted_p} omitted)" if omitted_p else ""
        lines.append(f"  Known pitfalls — CHECK BEFORE EXECUTING{suffix}:")
        lines.extend(pitfall_lines)
    if context_lines:
        omitted_c = len(context_mems) - len(context_lines)
        suffix = f" (+{omitted_c} omitted)" if omitted_c else ""
        lines.append(f"  Context{suffix}:")
        lines.extend(context_lines)
    if _full_lines and _full_lines[0]:
        # Claude Code caps each hook's injected context at 10,000 chars (over it: a 2 KB preview + file path), so the
        # memory lines go to the brief-part.py hooks, one part each (brief_ab.py › parts).
        _fl, _omitted = _full_lines
        _parts = brief_ab.split_parts(_fl)[:brief_ab.MAX_PARTS]
        try:
            brief_ab.write_parts(session_id, _parts)
            _shown = sum(p.count("\n    •") for p in _parts)
            _total = len(_fl) + _omitted
            lines.append(f"  Stored memories: {_shown} of {_total}, whole, in {len(_parts)} part(s) injected beside "
                         f"this brief.")
        except OSError:
            lines.append("  Stored memories: unavailable this session (could not write the parts file).")

if pending_memories:
    pending_budget = 400
    pending_used = 0
    pending_lines = []
    for m in pending_memories:
        type_ = m.get("type", "note")
        imp = m.get("importance", "?")
        preview = m.get("preview", "")[:150].replace("\n", " ")
        line = f"    • [{type_}, imp={imp}] {preview}"
        if pending_used + len(line) > pending_budget:
            break
        pending_lines.append(line)
        pending_used += len(line)
    if pending_lines:
        lines.append("\n  Pending rules (review → add to CLAUDE.md):")
        lines.extend(pending_lines)
        if len(pending_lines) < len(pending_memories):
            lines.append(f"  (+{len(pending_memories) - len(pending_lines)} more — get_memories(tags=[\"pending_review\"]))")

wiki_ptrs = _scan_wiki_pointers(project, cwd, _recent_paths)
if wiki_ptrs:
    wiki_budget = 300
    wiki_used = 0
    wiki_lines = []
    for wp in wiki_ptrs:
        line = f"    • {wp['path']} — {wp['title']}"
        if wiki_used + len(line) > wiki_budget:
            break
        wiki_lines.append(line)
        wiki_used += len(line)
    if wiki_lines:
        lines.append("  Wiki context (Read if relevant):")
        lines.extend(wiki_lines)

_wiki_roots_active = _get_wiki_roots(cwd) if cwd else []
_index_budget = 500 if _wiki_arm == "control" else 0    # map arms get the full index.md from wiki-map.py
_index_used = 0
for _wr in _wiki_roots_active[:2]:
    _idx_path = os.path.join(_wr, "index.md")
    if not os.path.isfile(_idx_path):
        continue
    try:
        _idx_raw = open(_idx_path, errors="replace").read(_index_budget - _index_used + 200)
    except Exception:
        continue
    _wiki_name = os.path.basename(_wr)
    _idx_lines = [f"    {l}" for l in _idx_raw.splitlines() if l.strip()][:18]
    if not _idx_lines:
        continue
    _block_lines = [f"  Wiki index ({_wiki_name}):"] + _idx_lines
    _block_str = "\n".join(_block_lines)
    if _index_used + len(_block_str) > _index_budget:
        remaining = _index_budget - _index_used
        if remaining > 80:
            _block_str = _block_str[:remaining].rsplit("\n", 1)[0] + "\n    …"
        else:
            break
    lines.append(_block_str)
    _index_used += len(_block_str)
    if _index_used >= _index_budget:
        break

_pending_wikis: list[str] = []
for _wr in _wiki_roots_active[:2]:
    _auto_dir = os.path.join(_wr, "raw", "auto")
    if not os.path.isdir(_auto_dir):
        continue
    _count = sum(1 for f in os.listdir(_auto_dir) if f.endswith(".md"))
    if _count:
        _pending_wikis.append(f"{os.path.basename(_wr)} ({_count})")
if _pending_wikis:
    lines.append(f"  Wiki drafts pending compile: {', '.join(_pending_wikis)} — run compile-wiki from the wiki root to update")

# Promote the fused memory+wiki retrieval primitive. recall() blends both into one
# cited answer with gap analysis; without this signpost the model calls get_memories
# and search_wiki separately and never uses the fusion (observed: 0 recall calls fleet-wide).
if pitfall_lines or context_lines:
    lines.append('  → recall("your question") — one cited answer synthesized over memory + wiki; prefer it over separate get_memories + search_wiki for a specific question.')

# Fleet status banner — silent when healthy, one line per unhealthy profile.
# Reuses the SessionStart hook that already fires everywhere instead of a new
# alert channel (2026-07-16 fleet-agent design: report to Mnemo, surface here).
try:
    import urllib.request as _urlreq
    import time as _time

    _req = _urlreq.Request(
        _mnemo_base + "/cli/fleet_status",
        data=b"{}",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with _urlreq.urlopen(_req, timeout=3) as _resp:
        _fleet = json.loads(_resp.read())
    _now = _time.time()
    _fleet_lines = []
    for _row in _fleet:
        # One malformed/stale row must never suppress every other profile's status.
        try:
            _reported = _row.get("reported_at", "")
            _stale = False
            try:
                from datetime import datetime as _dt
                _age = _now - _dt.fromisoformat(_reported.replace("Z", "+00:00")).timestamp()
                _stale = _age > 900  # 3 missed ~5-min cycles
            except Exception:
                pass
            _probes = _row.get("probes") or {}
            if isinstance(_probes, str):
                _probes = json.loads(_probes)
            _failing = [k for k, v in _probes.items() if isinstance(v, dict) and v.get("status") == "fail"]
            if _row.get("fetch_error") or _stale or _failing:
                _reason = (
                    "fetch error" if _row.get("fetch_error")
                    else "agent stale" if _stale
                    else f"{', '.join(_failing)} probe failing"
                )
                _fleet_lines.append(f"  ⚠ {_row.get('profile')}: {_reason}")
        except Exception:
            continue
    if _fleet_lines:
        lines.append("[mnemo] Fleet status:")
        lines.extend(_fleet_lines)
except Exception:
    pass  # fleet status is best-effort, never blocks the session prime

context = brief_ab.cap_text("\n".join(lines))   # Claude Code previews one hook over 10k chars

# Prepend setup hint if ~/.mnemo.env is missing (new install or unconfigured machine)
if not (Path.home() / ".mnemo.env").exists():
    _plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT", "~/.claude/plugins/mnemo-current")
    _hint = (
        f"⚠️  Mnemo not configured. Run to set up:\n"
        f"  bash {_plugin_root}/mnemo-setup.sh <server_url> <api_token>\n"
        f"  # Example: bash {_plugin_root}/mnemo-setup.sh http://localhost mcp_admin_token\n"
        f"Then restart Claude Code."
    )
    context = _hint + ("\n\n" + context if context else "")

# ---------------------------------------------------------------------------
# Output JSON for Claude Code to inject as additionalContext
# ---------------------------------------------------------------------------

print(json.dumps({
    "hookSpecificOutput": {
        "hookEventName": "SessionStart",
        "additionalContext": context,
    }
}))
sys.exit(0)
