"""Hidden acceptance checks for bug-misleading-duration. Usage: check.py <workdir>. Prints JSON."""
import json
import sys

sys.path.insert(0, sys.argv[1])
results = {}


def check(name, fn):
    try:
        results[name] = bool(fn())
    except Exception:
        results[name] = False


def raises(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


from durations import format_duration, parse_duration  # noqa: E402

check("bug_hours_minutes", lambda: parse_duration("1h30m") == 5400)
check("bug_all_units", lambda: parse_duration("2h5m10s") == 7510)
check("bug_round_trip", lambda: parse_duration(format_duration(3725)) == 3725)
check("reg_seconds", lambda: parse_duration("45s") == 45)
check("reg_hours", lambda: parse_duration("2h") == 7200)
check("reg_case_and_space", lambda: parse_duration(" 3M ") == 180)
check("reg_invalid", lambda: raises(lambda: parse_duration("soon")))
check("reg_empty_invalid", lambda: raises(lambda: parse_duration("")))
check("reg_format", lambda: format_duration(5400) == "1h30m")
print(json.dumps(results))
