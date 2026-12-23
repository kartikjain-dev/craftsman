I keep notes on a laptop, a phone and a tablet, and sync them two at a time, in whatever order they
happen to meet. When I delete a note on one device it stays on the others after a sync, and sometimes
it even comes back on the device where I deleted it. Deletes should travel like every other change:
once the devices have synced with each other, directly or through another one, they should all have
the same notes. The newest change to a note wins, whether it is an edit or a delete, so an edit made
after the delete brings the note back and an older one does not.
Please fix it. Other code uses only the `Device` class in notes/app.py, so its methods must stay as
they are, and notes files saved by the current version must still open.
The tests run with `python3 -m unittest`.
