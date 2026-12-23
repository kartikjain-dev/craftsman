from dataclasses import replace


class Store:
    """The notes of one device."""

    def __init__(self, device, revision=0, next_number=1, seen=None, notes=()):
        self.device = device
        self.revision = revision
        self.next_number = next_number
        self.seen = dict(seen or {})  # other device -> its revision at the last sync
        self._notes = {note.id: note for note in notes}

    def new_id(self):
        note_id = f"{self.device}-{self.next_number}"
        self.next_number += 1
        return note_id

    def find(self, note_id):
        return self._notes.get(note_id)

    def put(self, note):
        self.revision += 1
        self._notes[note.id] = replace(note, revision=self.revision)

    def remove(self, note_id):
        del self._notes[note_id]

    def all(self):
        return sorted(self._notes.values(), key=lambda note: note.id)
