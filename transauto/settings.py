import json
from pathlib import Path

SETTINGS = Path(__file__).parent.parent / "data" / "settings.json"


def load_monitor():
    if not SETTINGS.exists():
        return None
    position = json.loads(SETTINGS.read_text(encoding="utf-8")).get("monitor")
    return tuple(position) if position else None


def save_monitor(position):
    SETTINGS.write_text(json.dumps({"monitor": position}), encoding="utf-8")
