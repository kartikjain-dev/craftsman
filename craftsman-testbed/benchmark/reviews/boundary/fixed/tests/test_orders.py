import unittest
from datetime import date

from orders import Order
from receipts import receipt
from returns import ReturnError, request_return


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

    def test_return_refunds_the_price(self):
        self.order.mark_delivered(date(2030, 6, 1))
        self.assertEqual(request_return(self.order, "mug", 2, date(2030, 6, 10)), 1800)
        with self.assertRaises(ReturnError):
            request_return(self.order, "mug", 2, date(2030, 6, 10))

    def test_late_return(self):
        self.order.mark_delivered(date(2030, 6, 1))
        with self.assertRaises(ReturnError):
            request_return(self.order, "mug", 1, date(2030, 8, 1))

    def test_not_delivered(self):
        with self.assertRaises(ReturnError):
            request_return(self.order, "mug", 1, date(2030, 6, 10))
