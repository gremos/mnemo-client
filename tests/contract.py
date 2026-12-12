"""Test fakes serve get_memories rows with the server's keys only (contracts/get_memories_row.json)."""
import json
from pathlib import Path

KEYS = json.loads((Path(__file__).parent / "contracts" / "get_memories_row.json").read_text())["keys"]


def served(rows: list) -> list:
    """What the real server would send: contract keys only, so a fake can't hand the client a field it never gets."""
    return [{k: v for k, v in r.items() if k in KEYS} for r in rows]
