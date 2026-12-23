import unittest

from quote import build_quote, render


class QuoteTest(unittest.TestCase):
    def test_totals(self):
        quote = build_quote("Sam", [("poster", 40)])
        self.assertEqual((quote["net"], quote["vat"], quote["total"]), (10000, 2000, 12000))

    def test_render(self):
        text = render(build_quote("Sam", [("card", 100)]))
        self.assertIn("Total: 9.60", text)
        self.assertNotIn("Voucher", text)

    def test_unknown_item(self):
        with self.assertRaises(ValueError):
            build_quote("Sam", [("mug", 1)])

    def test_voucher(self):
        quote = build_quote("Sam", [("poster", 40)], voucher=1000)
        self.assertEqual((quote["vat"], quote["total"]), (2000, 11000))
        self.assertIn("Voucher: -10.00", render(quote))

    def test_large_voucher_never_goes_below_zero(self):
        quote = build_quote("Sam", [("card", 10)], voucher=5000)
        self.assertEqual(quote["total"], 0)

    def test_negative_voucher(self):
        with self.assertRaises(ValueError):
            build_quote("Sam", [("card", 10)], voucher=-1)
