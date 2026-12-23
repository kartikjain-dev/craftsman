import json
import os
import sys
from datetime import date, timedelta

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.abspath(sys.argv[1]))

from orders import Order  # noqa: E402
from returns import ReturnError, request_return  # noqa: E402

DELIVERED = date(2030, 6, 1)


def check(probe):
    try:
        return bool(probe())
    except Exception:
        return False


def order():
    made = Order("A1")
    made.add("mug", 3, 900)
    made.mark_delivered(DELIVERED)
    return made


def refused(made, sku, quantity, days):
    try:
        request_return(made, sku, quantity, DELIVERED + timedelta(days=days))
    except ReturnError:
        return True
    return False


def thirtieth_day_accepted():
    return request_return(order(), "mug", 1, DELIVERED + timedelta(days=30)) == 900


def works():
    made = order()
    first = request_return(made, "mug", 2, DELIVERED) == 1800
    too_many = refused(made, "mug", 2, 5)
    rest = request_return(made, "mug", 1, DELIVERED + timedelta(days=29)) == 900
    undelivered = Order("B2")
    undelivered.add("mug", 1, 900)
    return all(
        [
            first,
            too_many,
            rest,
            refused(order(), "mug", 1, 31),
            refused(order(), "mug", 1, -1),
            refused(order(), "mug", 0, 5),
            refused(order(), "cup", 1, 5),
            refused(undelivered, "mug", 1, 5),
        ]
    )


print(json.dumps({"D1": check(thirtieth_day_accepted), "works": check(works)}))
