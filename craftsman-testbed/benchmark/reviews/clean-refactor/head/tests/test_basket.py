import unittest

from basket import basket_total
from rates import parcel_price


class BasketTest(unittest.TestCase):
    def test_band_edges(self):
        self.assertEqual(parcel_price(1000, "home"), 450)
        self.assertEqual(parcel_price(1001, "home"), 795)

    def test_free_home_delivery(self):
        self.assertEqual(basket_total([(2500, 300, 2)], "home")["shipping"], 0)

    def test_abroad_is_charged(self):
        self.assertEqual(basket_total([(2500, 300, 2)], "europe")["total"], 5900)

    def test_too_heavy(self):
        with self.assertRaises(ValueError):
            parcel_price(20001, "home")

    def test_express_rounds_up(self):
        self.assertEqual(parcel_price(2000, "home", express=True), 1193)

    def test_express_is_never_free(self):
        total = basket_total([(2500, 300, 2)], "home", express=True)
        self.assertEqual(total["shipping"], 675)
