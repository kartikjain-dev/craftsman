"""Hidden acceptance checks for bug-repeated-utc. Usage: check.py <workdir>. Prints JSON."""
import json
import sys

sys.path.insert(0, sys.argv[1])
results = {}


def check(name, fn):
    try:
        results[name] = bool(fn())
    except Exception:
        results[name] = False


import events  # noqa: E402
import weekly  # noqa: E402

check("bug_offset_event_in_utc_week", lambda: weekly.weekly_counts(["2026-03-01T23:30:00-05:00"]) == {"2026-W10": 1})
check("bug_positive_offset_in_utc_week",
      lambda: weekly.weekly_counts(["2026-03-02T01:00:00+05:00"]) == {"2026-W09": 1})
check("bug_busiest_week_utc", lambda: weekly.busiest_week(
    ["2026-03-01T23:30:00-05:00", "2026-03-01T22:00:00-05:00", "2026-02-25T12:00:00+00:00"]) == "2026-W10")
check("reg_utc_weeks", lambda: weekly.weekly_counts(
    ["2026-03-02T10:00:00+00:00", "2026-03-10T10:00:00+00:00"]) == {"2026-W10": 1, "2026-W11": 1})
check("reg_year_boundary", lambda: weekly.weekly_counts(["2027-01-01T12:00:00+00:00"]) == {"2026-W53": 1})
check("reg_empty", lambda: weekly.busiest_week([]) is None)
check("reg_daily_counts_utc", lambda: events.daily_counts(["2026-03-01T23:30:00-05:00"]) == {"2026-03-02": 1})


def _raises(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


check("reg_to_utc_rejects_naive", lambda: _raises(lambda: events.to_utc("2026-03-01T10:00:00")))
print(json.dumps(results))
