"""The readings kept so far, a JSON list."""
import json
import os


def load(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return []


def save(path, rows):
    """Append rows. Return False if the file could not be read or written."""
    draft = path + ".new"
    try:
        existing = load(path)
        with open(draft, "w", encoding="utf-8") as handle:
            json.dump(existing + rows, handle)
        os.replace(draft, path)
    except (OSError, ValueError):
        return False
    finally:
        if os.path.exists(draft):
            os.remove(draft)
    return True
