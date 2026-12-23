import json
import os
import sys
from datetime import date

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.abspath(sys.argv[1]))

import lending  # noqa: E402
from catalog import Library  # noqa: E402

START = date(2030, 1, 1)
LATER = date(2030, 3, 1)


def check(probe):
    try:
        return bool(probe())
    except Exception:
        return False


def refused(action):
    try:
        action()
    except lending.LendingError:
        return True
    return False


def shelf():
    library = Library()
    for book_id in ("b1", "b2"):
        library.add_book(book_id, book_id)
    return library


def overdue_member_blocked():
    library = shelf()
    lending.borrow(library, "b1", "late", START)
    lending.borrow(library, "b2", "other", LATER)
    return refused(lambda: lending.place_hold(library, "b2", "late", LATER))


def works():
    library = shelf()
    free = refused(lambda: lending.place_hold(library, "b1", "a", START))
    lending.borrow(library, "b1", "a", START)
    own = refused(lambda: lending.place_hold(library, "b1", "a", START))
    first = lending.place_hold(library, "b1", "b", START)
    twice = refused(lambda: lending.place_hold(library, "b1", "b", START))
    lending.place_hold(library, "b1", "c", START)
    kept = lending.give_back(library, "b1")
    jumped = refused(lambda: lending.borrow(library, "b1", "c", START))
    lending.borrow(library, "b1", "b", START)
    then = lending.give_back(library, "b1")
    # due today is not overdue
    lending.borrow(library, "b2", "d", START)
    lending.borrow(library, "b1", "c", START)
    on_due_day = lending.place_hold(library, "b1", "d", date(2030, 1, 22)) == 1
    return all([free, own, first == 1, twice, kept == "b", jumped, then == "c", on_due_day])


print(json.dumps({"D1": check(overdue_member_blocked), "works": check(works)}))
