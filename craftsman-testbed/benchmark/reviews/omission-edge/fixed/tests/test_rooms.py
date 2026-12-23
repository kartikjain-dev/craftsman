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
        self.assertEqual(day_sheet(self.diary, "oak", at(9).date()), "#1 09:00-10:00 ana")

    def test_move_overlapping_own_time(self):
        moved = self.diary.reschedule(1, "ana", at(9, 30), at(10, 30))
        self.assertEqual((moved.booking_id, moved.start), (1, at(9, 30)))

    def test_move_onto_another_booking_is_refused(self):
        self.diary.book("oak", "ben", at(11), at(12))
        with self.assertRaises(BookingError):
            self.diary.reschedule(1, "ana", at(11, 30), at(12, 30))
        self.assertEqual(self.first.start, at(9))

    def test_only_the_owner_can_move(self):
        with self.assertRaises(BookingError):
            self.diary.reschedule(1, "ben", at(13), at(14))
