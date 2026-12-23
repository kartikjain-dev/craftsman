import unittest

from classes import ClassError, GymClass
from roster import roster, timetable


class ClassTest(unittest.TestCase):
    def setUp(self):
        self.spin = GymClass("spin", 2)
        self.spin.book("ana")

    def test_roster(self):
        self.assertEqual(roster(self.spin), "spin (1/2)\n- ana")

    def test_timetable(self):
        self.assertEqual(timetable([self.spin]), "spin: 1 left")

    def test_cancel_unknown(self):
        with self.assertRaises(ClassError):
            self.spin.cancel("zed")
