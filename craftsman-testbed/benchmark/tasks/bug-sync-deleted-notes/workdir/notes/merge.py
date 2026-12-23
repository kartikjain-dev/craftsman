def merge(store, incoming):
    """Take in a note from another device. The newest change wins; on a tie, ours stays."""
    ours = store.find(incoming.id)
    if ours is None or incoming.updated_at > ours.updated_at:
        store.put(incoming)
