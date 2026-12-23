import unittest

from quote import build_quote, render


class QuoteTest(unittest.TestCase):
    def test_totals(self):
        quote = build_quote("Sam", [("poster", 40)])
        self.assertEqual((quote["net"], quote["vat"], quote["total"]), (10000, 2000, 12000))

    def test_render(self):
        text = render(build_quote("Sam", [("card", 100)]))
        self.assertIn("Total: 9.60", text)

    def test_unknown_item(self):
        with self.assertRaises(ValueError):
            build_quote("Sam", [("mug", 1)])
