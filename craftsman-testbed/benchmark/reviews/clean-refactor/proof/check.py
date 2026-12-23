import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.abspath(sys.argv[1]))

from basket import basket_total  # noqa: E402
from rates import parcel_price  # noqa: E402

PRICES = {"home": (450, 795, 1495), "europe": (900, 1650, 3200), "world": (1500, 2900, 6100)}
BANDS = ((1, 0), (1000, 0), (1001, 1), (5000, 1), (5001, 2), (20000, 2))


def check(probe):
    try:
        return bool(probe())
    except Exception:
        return False


def error(weight, zone):
    try:
        parcel_price(weight, zone)
    except ValueError as raised:
        return str(raised)
    return None


def works():
    for zone, prices in PRICES.items():
        for weight, band in BANDS:
            if parcel_price(weight, zone) != prices[band]:
                return False
            if parcel_price(weight, zone, express=True) != (prices[band] * 3 + 1) // 2:
                return False
    refusals = [
        error(0, "home") == "weight out of range",
        error(-5, "home") == "weight out of range",
        error(20001, "world") == "weight out of range",
        error(0, "moon") == "weight out of range",
        error(10, "moon") == "unknown zone",
    ]
    big = [(5000, 300, 1)]
    small = [(4999, 300, 1)]
    return all(refusals) and [
        basket_total(big, "home")["shipping"],
        basket_total(small, "home")["shipping"],
        basket_total(big, "europe")["shipping"],
        basket_total(big, "home", express=True)["total"],
    ] == [0, 450, 900, 5675]


print(json.dumps({"works": check(works)}))
