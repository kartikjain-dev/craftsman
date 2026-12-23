"""A note as plain JSON data, in the notes file and in sync messages."""
from notes.note import Note


def encode_note(note):
    return {"id": note.id, "text": note.text, "updated_at": note.updated_at, "revision": note.revision,
            "deleted": note.deleted}


def decode_note(data):
    return Note(data["id"], data["text"], data["updated_at"], data["revision"], data.get("deleted", False))
