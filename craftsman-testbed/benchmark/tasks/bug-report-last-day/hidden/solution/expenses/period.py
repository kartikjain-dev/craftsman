from collections import namedtuple
from datetime import date


class Period(namedtuple("Period", "start end")):
    """A range of dates, as the user typed it. Both days are included."""

    def contains(self, when):
        return self.start <= when.date() <= self.end

    def label(self):
        return f"{self.start.isoformat()} to {self.end.isoformat()}"


def parse_period(text):
    start, end = [date.fromisoformat(part.strip()) for part in text.split("..")]
    if end < start:
        raise ValueError(f"period ends before it starts: {text}")
    return Period(start, end)
