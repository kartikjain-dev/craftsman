"""Two devices swap what changed since they last met."""
import json

from notes.codec import decode_note, encode_note
from notes.merge import merge


def pack(store, since):
    changed = [note for note in store.records() if note.revision > since]
    return json.dumps({"device": store.device, "revision": store.revision,
                       "notes": [encode_note(note) for note in changed]})


def receive(store, message):
    data = json.loads(message)
    for note in data["notes"]:
        merge(store, decode_note(note))
    store.seen[data["device"]] = data["revision"]


def sync(a, b):
    for_b = pack(a, since=b.seen.get(a.device, 0))
    for_a = pack(b, since=a.seen.get(b.device, 0))
    receive(b, for_b)
    receive(a, for_a)
