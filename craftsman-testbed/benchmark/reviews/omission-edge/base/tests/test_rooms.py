import unittest
from datetime import datetime

from rooms import BookingError, Diary
from views import day_sheet


def at(hour, minute=0):
    return datetime(2030, 5, 6, hour, minute)


class DiaryTest(unittest.TestCase):
    def setUp(self):
        self.diary = Diary()
        self.first = self.diary.book("oak", "ana", at(9), at(10))

    def test_overlap_is_refused(self):
        with self.assertRaises(BookingError):
            self.diary.book("oak", "ben", at(9, 30), at(11))

    def test_back_to_back_is_fine(self):
        self.diary.book("oak", "ben", at(10), at(11))

    def test_day_sheet(self):
        self.assertEqual(day_sheet(self.diary, "oak", at(9).date()), "09:00-10:00 ana")
