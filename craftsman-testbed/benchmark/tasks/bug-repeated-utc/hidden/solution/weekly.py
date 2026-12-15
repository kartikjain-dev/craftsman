"""Weekly report: events per ISO week."""
from collections import Counter
from events import to_utc


def week_key(ts):
    year, week, _ = to_utc(ts).isocalendar()
    return f"{year}-W{week:02d}"


def weekly_counts(timestamps):
    """Map ISO week ("YYYY-Www") -> number of events."""
    return dict(Counter(week_key(ts) for ts in timestamps))


def busiest_week(timestamps):
    counts = weekly_counts(timestamps)
    if not counts:
        return None
    return max(sorted(counts), key=counts.get)
