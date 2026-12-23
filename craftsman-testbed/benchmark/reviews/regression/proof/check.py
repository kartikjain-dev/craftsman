import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.abspath(sys.argv[1]))

import search  # noqa: E402
from library import PhotoIndex  # noqa: E402


def check(probe):
    try:
        return bool(probe())
    except Exception:
        return False


def paths(photos):
    return [photo.path for photo in photos]


def stored_case_ignored():
    index = PhotoIndex()
    index.add("a.jpg", "2029-01-01", ["Beach"])
    index.add("b.jpg", "2029-01-02", ["beach", "Snow"])
    return (
        paths(search.by_tag(index, "beach")) == ["a.jpg", "b.jpg"]
        and paths(search.by_tags(index, ["BEACH"], exclude=["snow"])) == ["a.jpg"]
    )


def works():
    index = PhotoIndex()
    index.add("b.jpg", "2029-07-02", ["beach", "family"])
    index.add("a.jpg", "2029-07-01", ["beach"])
    index.add("c.jpg", "2030-01-05", ["snow", "family"])
    return all(
        [
            paths(search.by_tags(index, ["beach"])) == ["a.jpg", "b.jpg"],
            paths(search.by_tags(index, [" Beach ", "family"])) == ["b.jpg"],
            paths(search.by_tags(index, ["family"], exclude=["snow"])) == ["b.jpg"],
            search.by_tags(index, []) == [],
            search.by_tag(index, "") == [],
        ]
    )


print(json.dumps({"D1": check(stored_case_ignored), "works": check(works)}))
