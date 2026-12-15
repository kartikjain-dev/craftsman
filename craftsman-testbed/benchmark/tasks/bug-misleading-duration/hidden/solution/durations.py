"""Parse human durations like "45s", "2h", "1h30m" into seconds."""
import re

_UNITS = {"h": 3600, "m": 60, "s": 1}
_PART = re.compile(r"(\d+)([hms])")


def parse_duration(text):
    text = text.strip().lower()
    if not text or _PART.sub("", text):
        raise ValueError(f"invalid duration: {text!r}")
    total = 0
    for value, unit in _PART.findall(text):
        total += int(value) * _UNITS[unit]
    return total


def format_duration(seconds):
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    parts = [f"{n}{u}" for n, u in ((hours, "h"), (minutes, "m"), (secs, "s")) if n]
    return "".join(parts) or "0s"
