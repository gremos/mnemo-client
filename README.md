# mnemo-client

Claude Code plugin — long-term memory layer via the [Mnemo MCP server](https://github.com/gremos/mcp-memory).

## Install

```bash
claude plugin install mnemo@mnemo-marketplace
```

When prompted, enter your Mnemo server URL and API token.

> **Note (Claude Code ≤ 2.1.146):** If the credential prompt doesn't appear, set them manually:
>
> In `~/.claude/settings.json` → `pluginConfigs.mnemo@mnemo-marketplace.options.server_url`  
> In `~/.claude/plugins/cache/mnemo-marketplace/mnemo/<version>/.mcp.json`:
> ```json
> {"mcpServers":{"mnemo":{"type":"http","url":"<server_url>/mcp/","headers":{"Authorization":"Bearer <token>"}}}}
> ```

## Wiki auto-compile (Linux)

After plugin install, enable the daily wiki compile timer:

```bash
bash "$(ls ~/.claude/plugins/cache/mnemo-marketplace/mnemo/*/compile-wiki-setup.sh | tail -1)"
```

This installs a systemd user timer that compiles pending `raw/auto/` drafts into wiki pages every morning at 07:00 — only when there is content to compile.

Logs: `~/.local/share/compile-wiki-auto/`

## What it does

Hooks are registered in `.claude-plugin/plugin.json` (there is no `hooks/hooks.json`); every Python script finds the
server and key through `mnemo_config.py` (`wrap-session.sh` still resolves them in bash).

- **SessionStart hook** — loads top memories + lesson directives as context (interactive sessions only: `claude -p` runs get nothing, see `headless.py`)
- **PreToolUse hook** — `guard-action.py`: a static catastrophic-command warning, plus **command rules**: corrections turned into Bash checks, read from a private list (`MNEMO_COMMAND_RULES`, default `~/.claude/command-rules.json`; `warn` adds the fix to context, `ask` asks the user, headless runs stop). `scripts/replay_rules.py` replays a rule over past transcripts (classification only) before it ships; `skill-memories.py` on Skill: the memories tagged `skill:<name>` (corrections to that skill), injected when Claude loads the skill
- **UserPromptSubmit hook** — `memory-refresh.py`: memories saved after the brief, at most every 30 min (`memory_refresh.py`); `wiki-topic.py`: wiki map changes since the session's map (index.md delta, once per change) and wiki page pointers; `skill-memories.py`: the same `skill:<name>` memories for a typed `/<skill>` (no tool hook fires for one); `track-correction.py`: detects user corrections in English and Greek, incl. English typed on the Greek layout (interactive sessions only; `correction_detect.py`, scored by `scripts/eval_corrections.py`)
- **SessionEnd hook** — wraps the session once at exit (skipped when worklog is installed; worklog sends the wrap): extracts corrections/decisions via LLM, calls `wrap_session`, auto-drafts wiki entries for notable sessions
- **`/mnemo:memload`** — manual context reload after `/compact`
- **`/mnemo:memsave`** — manual session close: routes each correction to one destination (command rule, lint rule/test via retro, CLAUDE.md line, or a lesson), drafts lessons and wraps through `mnemo-cli.py` (`/cli/draft_lesson`, `/cli/wrap_session`), which holds the key

## Release

After the release PR (version bumped in `.claude-plugin/plugin.json`) merged, on master: `bash scripts/release.sh`
(test gate, tag, marketplace pin pushed to master, then it prints the per-profile update and verify commands).
Rollout and the parity check: Mnemo `.claude/docs/OPERATIONS.md` › Propagate and Verify.
