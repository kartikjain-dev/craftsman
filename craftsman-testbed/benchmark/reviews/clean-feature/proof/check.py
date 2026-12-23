import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.abspath(sys.argv[1]))

from classes import ClassError, GymClass  # noqa: E402
from roster import roster  # noqa: E402


def check(probe):
    try:
        return bool(probe())
    except Exception:
        return False


def refused(action):
    try:
        action()
    except ClassError:
        return True
    return False


def works():
    spin = GymClass("spin", 1)
    results = [spin.book(name) for name in ("a", "b", "c", "d")]
    again = refused(lambda: spin.book("a")) and refused(lambda: spin.book("c"))
    left = spin.cancel("c")
    sheet = roster(spin).splitlines()
    moved = spin.cancel("a")
    after = spin.booked == ["b"]
    last = [spin.cancel("b"), spin.cancel("d")]
    return all(
        [
            results == ["booked", "waiting", "waiting", "waiting"],
            again,
            left is None,
            sheet == ["spin (1/1)", "- a", "Waiting:", "1. b", "2. d"],
            moved == "b" and after,
            last == ["d", None],
            spin.booked == [],
            refused(lambda: spin.cancel("a")),
        ]
    )


print(json.dumps({"works": check(works)}))
