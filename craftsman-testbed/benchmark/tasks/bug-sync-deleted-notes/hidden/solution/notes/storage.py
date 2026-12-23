"""The notes file of one device."""
import json

from notes.codec import decode_note, encode_note
from notes.store import Store


def save(store, path):
    data = {
        "device": store.device,
        "revision": store.revision,
        "next_number": store.next_number,
        "seen": store.seen,
        "notes": [encode_note(note) for note in store.records()],
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def load(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return Store(data["device"], data["revision"], data["next_number"], data["seen"],
                 [decode_note(note) for note in data["notes"]])
