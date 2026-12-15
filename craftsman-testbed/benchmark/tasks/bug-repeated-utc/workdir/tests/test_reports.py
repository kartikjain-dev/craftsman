import unittest

from events import daily_counts, to_utc
from weekly import busiest_week, weekly_counts


class EventsTest(unittest.TestCase):
    def test_to_utc_converts_offset(self):
        self.assertEqual(to_utc("2026-03-01T23:30:00-05:00").isoformat(), "2026-03-02T04:30:00+00:00")

    def test_daily_counts_use_utc_date(self):
        self.assertEqual(daily_counts(["2026-03-01T23:30:00-05:00"]), {"2026-03-02": 1})


class WeeklyTest(unittest.TestCase):
    def test_utc_timestamps(self):
        stamps = ["2026-03-02T10:00:00+00:00", "2026-03-03T10:00:00+00:00", "2026-03-10T10:00:00+00:00"]
        self.assertEqual(weekly_counts(stamps), {"2026-W10": 2, "2026-W11": 1})

    def test_busiest_week(self):
        stamps = ["2026-03-02T10:00:00+00:00", "2026-03-03T10:00:00+00:00", "2026-03-10T10:00:00+00:00"]
        self.assertEqual(busiest_week(stamps), "2026-W10")

    def test_empty(self):
        self.assertIsNone(busiest_week([]))


if __name__ == "__main__":
    unittest.main()
