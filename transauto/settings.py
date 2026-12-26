import json

from .paths import DATA

SETTINGS = DATA / "settings.json"


def load():
    if not SETTINGS.exists():
        return {}
    return json.loads(SETTINGS.read_text(encoding="utf-8"))


def save(name, value):
    SETTINGS.write_text(json.dumps({**load(), name: value}), encoding="utf-8")
