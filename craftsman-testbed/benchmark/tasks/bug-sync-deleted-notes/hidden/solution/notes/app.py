"""The class other code uses."""
import time

from notes import search, stats, storage, sync
from notes.note import Note
from notes.store import Store


def now():
    return int(time.time() * 1000)


class Device:
    def __init__(self, name, clock=now):
        """clock: returns the current time as a whole number. Later changes get higher ones."""
        self._store = Store(name)
        self._clock = clock

    @classmethod
    def open(cls, path, clock=now):
        device = cls("", clock)
        device._store = storage.load(path)
        return device

    def save(self, path):
        storage.save(self._store, path)

    def add(self, text):
        note_id = self._store.new_id()
        self._store.put(Note(note_id, text, self._clock()))
        return note_id

    def _existing(self, note_id):
        note = self._store.find(note_id)
        if note is None or note.deleted:
            raise KeyError(note_id)
        return note

    def read(self, note_id):
        return self._existing(note_id).text

    def edit(self, note_id, text):
        self._existing(note_id)
        self._store.put(Note(note_id, text, self._clock()))

    def delete(self, note_id):
        self._existing(note_id)
        self._store.put(Note(note_id, "", self._clock(), deleted=True))

    def notes(self):
        """All notes as {id: text}."""
        return {note.id: note.text for note in self._store.all()}

    def search(self, word):
        return search.search(self._store, word)

    def stats(self):
        return stats.stats(self._store)

    def sync_with(self, other):
        sync.sync(self._store, other._store)
