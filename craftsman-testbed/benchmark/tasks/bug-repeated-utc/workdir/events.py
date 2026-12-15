"""Event timestamp helpers. All reporting is done in UTC."""
from collections import Counter
from datetime import datetime, timezone


def to_utc(ts):
    """Parse an ISO-8601 timestamp with an offset and return an aware UTC datetime."""
    parsed = datetime.fromisoformat(ts)
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp without UTC offset: {ts!r}")
    return parsed.astimezone(timezone.utc)


def daily_counts(timestamps):
    """Map UTC date (YYYY-MM-DD) -> number of events."""
    return dict(Counter(to_utc(ts).date().isoformat() for ts in timestamps))
