def search(store, word):
    """Ids of the notes that contain word, in any case."""
    return [note.id for note in store.all() if word.lower() in note.text.lower()]
