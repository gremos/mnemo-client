"""mnemo_config.py — where every hook and mnemo-cli finds the Mnemo server and its key.

Order: plugin option > environment variable > the first env file that exists (~/.claude/skills/mnemo/.env, then
~/.mnemo.env). MNEMO_BASE_URL in ~/.mnemo.env is the single source on the laptop and the VMs since 2026-09-26:
without it the hooks fell back to localhost:80 and silently dropped corrections fleet-wide.
"""
from __future__ import annotations

import os

_ENV_FILES = ("~/.claude/skills/mnemo/.env", "~/.mnemo.env")


def _load_env() -> dict:
    for path in _ENV_FILES:
        try:
            out: dict = {}
            for line in open(os.path.expanduser(path)):
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip()
            return out
        except Exception:
            pass
    return {}


def cfg(key: str, default: str = "") -> str:
    return os.getenv(key) or _load_env().get(key, default)   # read per call: a few small reads per hook run


def api_key() -> str:
    return (os.environ.get("CLAUDE_PLUGIN_OPTION_API_TOKEN")
            or cfg("MNEMO_HOOK_KEY") or cfg("MNEMO_ADMIN_TOKEN") or cfg("MNEMO_API_KEY"))


def base_url() -> str:
    return (os.environ.get("CLAUDE_PLUGIN_OPTION_SERVER_URL")
            or cfg("MNEMO_BASE_URL").rstrip("/")
            or os.getenv("MCP_URL", "").replace("/mcp/", "").rstrip("/")
            or f"http://{cfg('MNEMO_HOST', 'localhost')}:{cfg('MNEMO_PORT', '80')}").rstrip("/")
