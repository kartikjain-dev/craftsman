import unittest

from items import Board
from page import render


class PageTest(unittest.TestCase):
    def setUp(self):
        self.board = Board()
        self.board.add("Red <scarf>", "Hall")
        self.board.add("Keys", "Car park")

    def test_items_are_escaped(self):
        self.assertIn("Red &lt;scarf&gt;", render(self.board))

    def test_claimed_items_are_hidden(self):
        self.board.claim(2)
        self.assertNotIn("Keys", render(self.board))

    def test_search_matches_place(self):
        page = render(self.board, "park")
        self.assertIn("Keys", page)
        self.assertNotIn("scarf&gt;", page)
        self.assertIn('value="park"', page)

    def test_no_match(self):
        page = render(self.board, "<b>")
        self.assertIn("Nothing matches &lt;b&gt;.", page)
        self.assertNotIn("<b>", page)

    def test_clear_is_offered(self):
        self.assertIn("Clear", render(self.board, "keys"))
