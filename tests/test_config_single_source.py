"""Server URL and key resolve in one place (mnemo_config.py). Retro 2026-12-06: the same block was copied into 6
scripts and had started to drift (a fallback caught a different exception in one copy)."""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
COPIES = re.compile(r"def _load_legacy_env|CLAUDE_PLUGIN_OPTION_SERVER_URL|CLAUDE_PLUGIN_OPTION_API_TOKEN")


def test_no_script_resolves_the_server_config_itself():
    offenders = [p.name for p in [*ROOT.glob("*.py"), *ROOT.glob("hooks/*.py")]
                 if p.name != "mnemo_config.py" and COPIES.search(p.read_text())]
    assert offenders == [], f"use mnemo_config.cfg / api_key / base_url instead: {offenders}"
