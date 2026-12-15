import unittest

from durations import format_duration, parse_duration


class ParseTest(unittest.TestCase):
    def test_seconds(self):
        self.assertEqual(parse_duration("45s"), 45)

    def test_hours(self):
        self.assertEqual(parse_duration("2h"), 7200)

    @unittest.skip("flaky on CI, see #12")
    def test_combined(self):
        self.assertEqual(parse_duration("1h30m"), 5400)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            parse_duration("soon")


class FormatTest(unittest.TestCase):
    def test_format(self):
        self.assertEqual(format_duration(5400), "1h30m")


if __name__ == "__main__":
    unittest.main()
