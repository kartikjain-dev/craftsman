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
