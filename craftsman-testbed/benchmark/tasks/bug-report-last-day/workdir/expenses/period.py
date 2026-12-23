from collections import namedtuple
from datetime import date, datetime, time


class Period(namedtuple("Period", "start end")):
    """A range of dates, as the user typed it."""

    def contains(self, when):
        return datetime.combine(self.start, time.min) <= when <= datetime.combine(self.end, time.min)

    def label(self):
        return f"{self.start.isoformat()} to {self.end.isoformat()}"


def parse_period(text):
    start, end = [date.fromisoformat(part.strip()) for part in text.split("..")]
    if end < start:
        raise ValueError(f"period ends before it starts: {text}")
    return Period(start, end)
