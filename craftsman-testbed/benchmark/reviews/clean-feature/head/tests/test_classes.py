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

    def test_full_class_queues(self):
        self.assertEqual(self.spin.book("ben"), "booked")
        self.assertEqual(self.spin.book("cam"), "waiting")
        self.assertEqual(self.spin.book("dee"), "waiting")
        self.assertIn("Waiting:\n1. cam\n2. dee", roster(self.spin))
        self.assertEqual(self.spin.cancel("ana"), "cam")
        self.assertEqual(self.spin.booked, ["ben", "cam"])

    def test_leaving_the_waiting_list(self):
        self.spin.book("ben")
        self.spin.book("cam")
        self.assertIsNone(self.spin.cancel("cam"))
        self.assertEqual(self.spin.booked, ["ana", "ben"])
