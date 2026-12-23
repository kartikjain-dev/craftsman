"""One temperature reading per line: bed,ISO time,celsius."""
from datetime import datetime


def parse_line(line):
    parts = [part.strip() for part in line.split(",")]
    if len(parts) != 3:
        raise ValueError("expected bed,time,celsius")
    bed, stamp, celsius = parts
    if not bed:
        raise ValueError("no bed name")
    datetime.fromisoformat(stamp)
    value = float(celsius)
    if not -40 <= value <= 80:
        raise ValueError("temperature out of range")
    return [bed, stamp, value]


def highest(rows):
    best = {}
    for bed, _stamp, value in rows:
        best[bed] = max(value, best.get(bed, value))
    return best
