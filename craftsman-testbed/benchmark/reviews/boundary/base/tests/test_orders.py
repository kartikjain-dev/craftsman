import unittest
from datetime import date

from orders import Order
from receipts import receipt


class OrderTest(unittest.TestCase):
    def setUp(self):
        self.order = Order("A1")
        self.order.add("mug", 3, 900)

    def test_total_and_receipt(self):
        self.assertEqual(self.order.total(), 2700)
        self.assertIn("mug x3  27.00", receipt(self.order))

    def test_delivery_happens_once(self):
        self.order.mark_delivered(date(2030, 6, 1))
        with self.assertRaises(ValueError):
            self.order.mark_delivered(date(2030, 6, 2))
