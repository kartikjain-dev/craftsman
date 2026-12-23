"""The readings kept so far, a JSON list."""
import json


def load(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return []


def save(path, rows):
    existing = load(path)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(existing + rows, handle)
