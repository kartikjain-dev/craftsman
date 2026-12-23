import itertools
import os
import tempfile
import unittest

from notes.app import Device


class DeviceTest(unittest.TestCase):
    def setUp(self):
        ticks = itertools.count(1)
        self.clock = lambda: next(ticks)
        self.laptop = Device("laptop", self.clock)
        self.phone = Device("phone", self.clock)

    def test_sync_sends_new_notes_both_ways(self):
        a = self.laptop.add("buy milk")
        b = self.phone.add("call home")
        self.laptop.sync_with(self.phone)
        self.assertEqual(self.laptop.notes(), {a: "buy milk", b: "call home"})
        self.assertEqual(self.phone.notes(), self.laptop.notes())

    def test_newest_edit_wins(self):
        a = self.laptop.add("buy milk")
        self.laptop.sync_with(self.phone)
        self.laptop.edit(a, "buy oat milk")
        self.phone.edit(a, "buy bread")
        self.laptop.sync_with(self.phone)
        self.assertEqual(self.laptop.read(a), "buy bread")
        self.assertEqual(self.phone.read(a), "buy bread")

    def test_delete(self):
        a = self.laptop.add("buy milk")
        self.laptop.add("call home")
        self.laptop.delete(a)
        self.assertEqual(self.laptop.search("milk"), [])
        self.assertEqual(self.laptop.stats(), {"notes": 1, "words": 2})
        with self.assertRaises(KeyError):
            self.laptop.read(a)

    def test_save_and_open(self):
        a = self.laptop.add("buy milk")
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "laptop.json")
            self.laptop.save(path)
            reopened = Device.open(path, self.clock)
        self.assertEqual(reopened.notes(), {a: "buy milk"})
        self.assertNotEqual(reopened.add("call home"), a)


if __name__ == "__main__":
    unittest.main()
