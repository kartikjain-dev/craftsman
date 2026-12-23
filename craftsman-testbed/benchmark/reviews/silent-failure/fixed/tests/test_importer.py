import contextlib
import io
import os
import tempfile
import unittest

import importer
from readings import highest
from store import load, save


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source = os.path.join(self.tmp.name, "in.csv")
        self.target = os.path.join(self.tmp.name, "data.json")
        self.errors = io.StringIO()

    def run_import(self, text):
        with open(self.source, "w") as handle:
            handle.write(text)
        with contextlib.redirect_stdout(io.StringIO()):
            with contextlib.redirect_stderr(self.errors):
                return importer.main([self.source, self.target])

    def test_import_appends(self):
        self.run_import("north,2030-02-01T08:00,11.5\n")
        self.assertEqual(self.run_import("north,2030-02-01T09:00,13\n"), 0)
        self.assertEqual(highest(load(self.target)), {"north": 13.0})

    def test_bad_line_is_reported_and_the_rest_kept(self):
        status = self.run_import("\nnorth,soon,9\nsouth,2030-02-01T08:00,9\n")
        self.assertEqual(status, 1)
        self.assertIn("line 2:", self.errors.getvalue())
        self.assertEqual(len(load(self.target)), 1)

    def test_save_reports_an_unwritable_place(self):
        missing = os.path.join(self.tmp.name, "gone", "data.json")
        self.assertFalse(save(missing, []))
