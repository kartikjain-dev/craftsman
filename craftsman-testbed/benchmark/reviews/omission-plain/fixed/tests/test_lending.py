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

    def test_returned_book_is_kept_for_first_in_queue(self):
        lending.borrow(self.library, "b1", "m1", self.today)
        self.assertEqual(lending.place_hold(self.library, "b1", "m2", self.today), 1)
        self.assertEqual(lending.place_hold(self.library, "b1", "m3", self.today), 2)
        self.assertEqual(lending.give_back(self.library, "b1"), "m2")
        with self.assertRaises(lending.LendingError):
            lending.borrow(self.library, "b1", "m3", self.today)
        lending.borrow(self.library, "b1", "m2", self.today)
        self.assertEqual(self.library.holds["b1"], ["m3"])

    def test_no_hold_on_a_free_book(self):
        with self.assertRaises(lending.LendingError):
            lending.place_hold(self.library, "b1", "m1", self.today)
