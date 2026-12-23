def stats(store):
    notes = store.all()
    return {"notes": len(notes), "words": sum(len(note.text.split()) for note in notes)}
