import unittest

from pricing import line_total, order_total


class PricingTest(unittest.TestCase):
    def test_small_order_has_no_discount(self):
        self.assertEqual(line_total(250, 3), 750)

    def test_large_order_is_discounted(self):
        self.assertEqual(line_total(100, 20), 1800)

    def test_negative_quantity_rejected(self):
        with self.assertRaises(ValueError):
            line_total(100, -1)

    def test_order_total_sums_lines(self):
        self.assertEqual(order_total([(250, 3), (100, 20)]), 2550)


if __name__ == "__main__":
    unittest.main()
