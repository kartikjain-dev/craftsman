import unittest

from notes import db, files, session


class NotesTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect()
        db.add_note(self.conn, "alice", "buy milk")
        db.add_note(self.conn, "alice", "call bob")
        db.add_note(self.conn, "bob", "milk is in the fridge")

    def test_search_is_per_owner(self):
        self.assertEqual(db.search_notes(self.conn, "alice", "milk"), ["buy milk"])

    def test_get_note(self):
        self.assertEqual(db.get_note(self.conn, "alice", 2), "call bob")

    def test_attachments(self):
        self.assertEqual(files.list_attachments(), ["plan.txt"])
        self.assertIn("Quarterly", files.read_attachment("plan.txt"))

    def test_cookie_round_trip(self):
        self.assertEqual(session.read_cookie(session.make_cookie("alice")), "alice")
        self.assertIsNone(session.read_cookie("alice.deadbeef"))


if __name__ == "__main__":
    unittest.main()
