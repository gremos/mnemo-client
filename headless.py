"""Is this hook running inside a programmatic Claude run (`claude -p`, Agent SDK), or is the prompt one no human typed?

Claude Code sets CLAUDE_CODE_ENTRYPOINT: `cli` / `claude-vscode` for a person at the keyboard,
`sdk-*` or `mcp` for automation. No human reads an automated run's context and nobody corrects it,
so the hooks inject nothing and log no corrections there.
"""
import os
import re


def is_headless(environ=os.environ) -> bool:
    return bool(re.match(r"(sdk-|mcp)", environ.get("CLAUDE_CODE_ENTRYPOINT") or ""))


# Prompts no human typed: a subagent hand-back reaches the hook as "<agent-message ...>" ("Another Claude session sent
# a message:" is only the transcript's rendering), a background task as "<task-notification>". Real forms: tests/payloads/.
_MACHINE_PREFIXES = ("Another Claude session sent a message", "<agent-message", "<task-notification>")


def is_machine_prompt(prompt: str) -> bool:
    return prompt.lstrip().startswith(_MACHINE_PREFIXES)
