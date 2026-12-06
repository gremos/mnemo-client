"""Server URL and key resolve in one place (mnemo_config.py). Retro 2026-12-06: the same block was copied into 6
scripts and had drifted (fleet-probes.py never read MNEMO_BASE_URL, so on the VMs it probed localhost:80)."""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
COPIES = re.compile(r"def _load_legacy_env|def _load_env|def _env\(|CLAUDE_PLUGIN_OPTION_(SERVER_URL|API_TOKEN)"
                    r"|[\"']MNEMO_(HOOK_KEY|BASE_URL)[\"']")
# compile-wiki-setup writes ~/.mnemo.env during setup; the sanitizer only lists secret names it redacts.
ALLOWED = {"mnemo_config.py", "compile-wiki-setup.py", "mnemo_wiki_sanitizer.py"}


def test_no_script_resolves_the_server_config_itself():
    offenders = [p.name for p in [*ROOT.glob("*.py"), *ROOT.glob("hooks/*.py")]
                 if p.name not in ALLOWED and COPIES.search(p.read_text())]
    assert offenders == [], f"use mnemo_config.cfg / api_key / base_url instead: {offenders}"
