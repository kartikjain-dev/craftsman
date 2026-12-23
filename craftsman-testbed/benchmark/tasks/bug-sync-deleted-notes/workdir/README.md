# Notes

Notes on several devices, without a server. Each device keeps its notes in its own file and syncs
with one other device at a time.

- `notes/app.py`: `Device`, the class other code uses. An id that is unknown or deleted raises `KeyError`.
- `notes/store.py`: one device's notes in memory. Every change gets the next revision number.
- `notes/storage.py`: the notes file.
- `notes/sync.py`: sends what changed since the last sync with the other device.
- `notes/merge.py`: takes in a note from another device. The newest change wins.
  Two changes to one note at exactly the same time are out of scope.
- `notes/codec.py`: a note as JSON data, for the file and for sync.
- `notes/search.py`, `notes/stats.py`: read-only views.
