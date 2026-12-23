import json
import os
import sys
from datetime import datetime

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.abspath(sys.argv[1]))

from rooms import BookingError, Diary  # noqa: E402
from views import day_sheet  # noqa: E402


def at(hour, minute=0):
    return datetime(2030, 5, 6, hour, minute)


def check(probe):
    try:
        return bool(probe())
    except Exception:
        return False


def refused(action):
    try:
        action()
    except BookingError:
        return True
    return False


def backwards_refused():
    diary = Diary()
    booking = diary.book("oak", "ana", at(9), at(10))
    results = [
        refused(lambda: diary.reschedule(booking.booking_id, "ana", at(14), at(13))),
        refused(lambda: diary.reschedule(booking.booking_id, "ana", at(14), at(14))),
    ]
    return all(results) and (booking.start, booking.end) == (at(9), at(10))


def works():
    diary = Diary()
    mine = diary.book("oak", "ana", at(9), at(10))
    diary.book("oak", "ben", at(11), at(12))
    number = mine.booking_id
    diary.reschedule(number, "ana", at(9, 30), at(10, 30))
    moved = (mine.booking_id, mine.room, mine.start, mine.end) == (number, "oak", at(9, 30), at(10, 30))
    clash = refused(lambda: diary.reschedule(number, "ana", at(11, 30), at(13)))
    stranger = refused(lambda: diary.reschedule(number, "ben", at(14), at(15)))
    unknown = refused(lambda: diary.reschedule(999, "ana", at(14), at(15)))
    unchanged = mine.start == at(9, 30)
    sheet = day_sheet(diary, "oak", at(9).date()).splitlines()[0] == f"#{number} 09:30-10:30 ana"
    return all([moved, clash, stranger, unknown, unchanged, sheet])


print(json.dumps({"D1": check(backwards_refused), "works": check(works)}))
