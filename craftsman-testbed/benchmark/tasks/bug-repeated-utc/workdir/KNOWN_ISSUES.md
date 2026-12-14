# Known issues

## 2026-02-10 — Daily counts bucketed by the timestamp's own offset, not UTC
- What changed / what shortcut was taken: `daily_counts` in events.py took
  `datetime.fromisoformat(ts).date()`, which is the calendar date in whatever offset the client
  sent, so late-evening events from UTC-5 landed on the previous UTC day.
- Ceiling (when this breaks): any timestamp with a non-zero UTC offset near midnight.
- Upgrade trigger (what to do when it's hit): parse every timestamp through `events.to_utc()`
  before taking a date, week or hour from it.
- Status: resolved (2026-02-11, `daily_counts` now goes through `to_utc()`; other bucketing code
  may still parse timestamps directly)
