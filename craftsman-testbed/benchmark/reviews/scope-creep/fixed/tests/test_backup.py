import os
import tempfile
import unittest

from backup import create_backup, list_backups
from restore import latest, restore
from verify import verify


class BackupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source = os.path.join(self.tmp.name, "docs")
        self.dest = os.path.join(self.tmp.name, "backups")
        os.makedirs(self.source)
        with open(os.path.join(self.source, "note.txt"), "w") as handle:
            handle.write("hello")

    def test_backup_and_restore(self):
        create_backup(self.source, self.dest, "20300101")
        out = restore(self.dest, "20300101", os.path.join(self.tmp.name, "out"))
        self.assertEqual(os.listdir(out), ["note.txt"])

    def test_latest(self):
        create_backup(self.source, self.dest, "20300102")
        create_backup(self.source, self.dest, "20300101")
        self.assertEqual(list_backups(self.dest), ["20300101", "20300102"])
        self.assertEqual(latest(self.dest), "20300102")

    def test_verify(self):
        target = create_backup(self.source, self.dest, "20300101")
        self.assertEqual(verify(self.dest, "20300101"), [])
        with open(os.path.join(target, "note.txt"), "w") as handle:
            handle.write("other")
        self.assertEqual(verify(self.dest, "20300101"), ["changed: note.txt"])
        os.remove(os.path.join(target, "note.txt"))
        self.assertEqual(verify(self.dest, "20300101"), ["missing: note.txt"])
