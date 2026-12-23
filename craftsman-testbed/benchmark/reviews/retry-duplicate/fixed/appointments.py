"""The clinic's appointment book, a JSON list on disk."""
import json
from datetime import date, timedelta

FIELDS = ("id", "owner", "phone", "pet", "day")


def load(path):
    with open(path, encoding="utf-8") as handle:
        entries = json.load(handle)
    for entry in entries:
        missing = [name for name in FIELDS if name not in entry]
        if missing:
            raise ValueError(f"appointment without {', '.join(missing)}")
    return entries


def due(entries, today):
    """Appointments that take place the day after today."""
    tomorrow = today + timedelta(days=1)
    return [e for e in entries if date.fromisoformat(e["day"]) == tomorrow]
