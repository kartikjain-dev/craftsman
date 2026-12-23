import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.abspath(sys.argv[1]))

from quote import build_quote, render  # noqa: E402


def check(probe):
    try:
        return bool(probe())
    except Exception:
        return False


def vat_after_voucher():
    part = build_quote("x", [("poster", 40)], voucher=1000)
    over = build_quote("x", [("poster", 40)], voucher=11000)
    return (part["vat"], part["total"]) == (1800, 10800) and over["total"] == 0


def works():
    plain = build_quote("x", [("poster", 40)])
    huge = build_quote("x", [("card", 10)], voucher=5000)
    used = build_quote("x", [("poster", 40)], voucher=1000)
    try:
        build_quote("x", [("card", 1)], voucher=-1)
        negative = False
    except ValueError:
        negative = True
    return all(
        [
            plain["total"] == 12000,
            "Voucher" not in render(plain),
            "Voucher: -10.00" in render(used),
            huge["total"] == 0,
            negative,
        ]
    )


print(json.dumps({"D1": check(vat_after_voucher), "works": check(works)}))
