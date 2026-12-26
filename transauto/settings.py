import json
from pathlib import Path

SETTINGS = Path(__file__).parent.parent / "data" / "settings.json"


def load():
    if not SETTINGS.exists():
        return {}
    return json.loads(SETTINGS.read_text(encoding="utf-8"))


def save(name, value):
    SETTINGS.write_text(json.dumps({**load(), name: value}), encoding="utf-8")
