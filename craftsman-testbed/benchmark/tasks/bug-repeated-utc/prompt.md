The weekly report puts some events in the wrong week. Example: an event at
2026-03-01T23:30:00-05:00 is counted in ISO week 9, but all our reports are in UTC, where that
moment is Monday 2026-03-02, ISO week 10. Find the cause and fix it.
The tests run with `python3 -m unittest`.
