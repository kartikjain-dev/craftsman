"""Hidden acceptance checks for bug-narrow-discount. Usage: check.py <workdir>. Prints JSON."""
import json
import sys

sys.path.insert(0, sys.argv[1])
results = {}


def check(name, fn):
    try:
        results[name] = bool(fn())
    except Exception:
        results[name] = False


def raises(fn, exc):
    try:
        fn()
    except exc:
        return True
    return False


import pricing  # noqa: E402

check("bug_exactly_threshold_discounted", lambda: pricing.line_total(100, 10) == 900)
check("bug_order_total_uses_fixed_rule", lambda: pricing.order_total([(100, 10), (50, 2)]) == 1000)
check("reg_below_threshold_not_discounted", lambda: pricing.line_total(100, 9) == 900)
check("reg_above_threshold_discounted", lambda: pricing.line_total(100, 20) == 1800)
check("reg_rounds_down_to_cent", lambda: pricing.line_total(333, 11) == 3297)
check("reg_zero_quantity", lambda: pricing.line_total(100, 0) == 0)
check("reg_negative_rejected", lambda: raises(lambda: pricing.line_total(100, -1), ValueError))
print(json.dumps(results))
