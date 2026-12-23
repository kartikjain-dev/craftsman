import unittest

import search
from library import PhotoIndex


def paths(photos):
    return [photo.path for photo in photos]


class SearchTest(unittest.TestCase):
    def setUp(self):
        self.index = PhotoIndex()
        self.index.add("b.jpg", "2029-07-02", ["beach", "family"])
        self.index.add("a.jpg", "2029-07-01", ["beach"])
        self.index.add("c.jpg", "2030-01-05", ["snow", "family"])

    def test_by_tag_is_ordered_by_date(self):
        self.assertEqual(paths(search.by_tag(self.index, "beach")), ["a.jpg", "b.jpg"])

    def test_by_year(self):
        self.assertEqual(paths(search.by_year(self.index, 2030)), ["c.jpg"])

    def test_tag_counts(self):
        self.assertEqual(search.tag_counts(self.index)["family"], 2)

    def test_every_tag_is_required(self):
        found = search.by_tags(self.index, ["beach", "family"])
        self.assertEqual(paths(found), ["b.jpg"])

    def test_excluded_tags(self):
        found = search.by_tags(self.index, ["family"], exclude=["snow"])
        self.assertEqual(paths(found), ["b.jpg"])

    def test_query_spacing_and_case(self):
        self.assertEqual(paths(search.by_tags(self.index, [" SNOW "])), ["c.jpg"])

    def test_no_tags_finds_nothing(self):
        self.assertEqual(search.by_tags(self.index, []), [])
