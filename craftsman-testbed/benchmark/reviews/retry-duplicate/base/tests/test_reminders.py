import json
import os
import tempfile
import unittest
from datetime import date

from reminders import send_reminders

BOOK = [
    {"id": "a1", "owner": "Jo", "phone": "100", "pet": "Biscuit", "day": "2030-04-02"},
    {"id": "a2", "owner": "Max", "phone": "200", "pet": "Pepper", "day": "2030-04-09"},
]


class Gateway:
    def __init__(self):
        self.sent = []

    def send(self, phone, text):
        self.sent.append(phone)


class ReminderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book = os.path.join(self.tmp.name, "book.json")
        with open(self.book, "w") as handle:
            json.dump(BOOK, handle)

    def test_only_tomorrow_is_reminded(self):
        gateway = Gateway()
        self.assertEqual(send_reminders(self.book, date(2030, 4, 1), gateway), 1)
        self.assertEqual(gateway.sent, ["100"])
