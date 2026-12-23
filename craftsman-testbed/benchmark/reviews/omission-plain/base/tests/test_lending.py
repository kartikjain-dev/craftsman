import unittest
from datetime import date

import lending
from catalog import Library


class LendingTest(unittest.TestCase):
    def setUp(self):
        self.library = Library()
        self.library.add_book("b1", "Tides")
        self.today = date(2030, 3, 1)

    def test_borrow_sets_due_date(self):
        loan = lending.borrow(self.library, "b1", "m1", self.today)
        self.assertEqual(loan.due, date(2030, 3, 22))

    def test_cannot_borrow_twice(self):
        lending.borrow(self.library, "b1", "m1", self.today)
        with self.assertRaises(lending.LendingError):
            lending.borrow(self.library, "b1", "m2", self.today)
