import contextlib
import io
import os
import tempfile
import unittest

import importer
from readings import highest
from store import load


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source = os.path.join(self.tmp.name, "in.csv")
        self.target = os.path.join(self.tmp.name, "data.json")

    def run_import(self, text):
        with open(self.source, "w") as handle:
            handle.write(text)
        with contextlib.redirect_stdout(io.StringIO()):
            return importer.main([self.source, self.target])

    def test_import_appends(self):
        self.run_import("north,2030-02-01T08:00,11.5\n")
        self.assertEqual(self.run_import("north,2030-02-01T09:00,13\n"), 0)
        self.assertEqual(highest(load(self.target)), {"north": 13.0})
