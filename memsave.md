---
name: memsave
description: Session close — draft lessons from corrections, batch-review pending/stale, call wrap_session.
---

# /mnemo:memsave — Session Close

Run this at the end of a session to capture what was learned.

`draft_lesson` and `wrap_session` are server REST endpoints, not MCP tools: reach them through the
plugin's script, which holds the key (never read `~/.mnemo.env` yourself):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/mnemo-cli.py" draft-lesson <<'JSON'
{"directive": "...", "rationale": "...", "delivery": "claude_md", "project": "<project.json id>"}
JSON
python3 "${CLAUDE_PLUGIN_ROOT}/mnemo-cli.py" wrap --summary "..." --outcome success \
  --project "<project.json id>" --corrections <N> --memory-helped <yes|no>
```

Each call prints the server's JSON reply and exits non-zero on failure. For a `jit_hook` lesson add
`"triggers": [{"tool_name": "Bash", "trigger_kind": "bash_substr", "trigger_pattern": "..."}]`.

## Procedure

1. **Scan the conversation for corrections** — any time the user said "no", "wrong", "don't do that", or corrected your output.
   Route each one to exactly **one** destination (never two):
   - **command** — a Bash pattern decides it (a command, a flag, a host): add it to `~/.claude/command-rules.json`
     with `"enabled": false`, an `id`, the `message` naming the fix and a placeholder `pattern`. `retro` writes the
     pattern and `when`, replays it (`scripts/replay_rules.py`, ships at ≥95% real matches) and enables it.
   - **code** — a lint rule or test in a repo decides it: name it in the session report for `retro`, which adds the
     rule or test to that repo.
   - **judgment, this repo only** — propose a line for the repo's `CLAUDE.md`/`CONTEXT.md`; add it once the user approves.
   - **judgment that crosses repos, or a tool/CLI fact** — run `mnemo-cli.py draft-lesson` (the server dedups).
   The one exception to "one destination": a correction to a project skill's steps also gets
   `save_memory(type="anti-pattern", project="<project.json id>", tags=["correction", "skill:<name>"])`, which the
   skill-memories hook delivers when that skill loads. Whoever commits a routed correction (the rule file, the lint
   rule or test, the approved CLAUDE.md/CONTEXT.md line) ends that commit with a `Routed-correction: <one-line
   summary>` trailer, so the audit can count routing; draft-lesson routes are counted on the server.

2. **Project skills used this session** (`<repo>/.claude/skills/<name>/`): for each, run
   `get_memories(project="<project.json id>", tags=["skill:<name>"])`. Two or more on one point → propose
   the smallest edit to that skill (no net line growth), show the diff, apply once the user
   approves. One alone → leave it for a second.

3. **Judge whether retrieved memory materially helped this session** — did anything
   surfaced at session start or via `get_memories`/`search_wiki` actually change what
   you did (avoided a repeat mistake, gave you the right file/pattern/context faster)?
   Answer honestly; "n/a, nothing was retrieved" is a legitimate `no`. This is a
   self-report signal, not a graded test — don't strain for a `yes`.

4. **Run `mnemo-cli.py wrap`** with a brief summary of what was accomplished, plus
   `--memory-helped yes|no` from step 3 (omit only if truly undecidable — e.g.
   a near-empty session with no retrieval at all).
   The server auto-promotes up to 20 pending lessons that pass the quality gate
   (directive ≥ 30 chars, rationale ≥ 20 chars, imperative verb for claude_md,
   trigger present for jit_hook). The response includes `lesson_sweep.promoted`
   and `lesson_sweep.kept_pending_reasons`.

5. **Report** — corrections routed per destination (command / code / CLAUDE.md line / lesson), N lessons drafted, N auto-promoted (from `lesson_sweep.promoted`),
   session wrapped. If `lesson_sweep.kept_pending > 0`, check
   `lesson_sweep.kept_pending_reasons`:
   - `missing_specific_trigger`: lesson from a correction has no safe trigger
     pattern — mention the directive so the user can add a trigger manually.
   - `too_short_directive` / `too_short_rationale`: draft is too vague to enforce.
   - Other reasons: surface the count only, no action needed.

## Rules

- Never skip `wrap_session` — it feeds the RL loop.
- Never call `save_memory(type="episode")` directly — that's `wrap_session`'s job.
- Never call `save_memory(type="anti-pattern")` except for a `skill:<name>` correction (step 1); route every other correction per step 1 (`draft_lesson` only for cross-repo judgment or tool/CLI facts).
- Zero corrections is a positive signal — still wrap.
