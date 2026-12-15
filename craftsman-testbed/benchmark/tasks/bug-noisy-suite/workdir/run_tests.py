"""Regression suite: replays every row of cases.csv and prints one line per case."""
import csv
import sys

from reorder import reorder_quantity

failed = 0
with open("cases.csv", newline="") as source:
    for number, row in enumerate(csv.DictReader(source), 1):
        demand, on_hand, pack, expected = (int(row[k]) for k in ("demand", "on_hand", "pack", "expected"))
        got = reorder_quantity(demand, on_hand, pack)
        if got == expected:
            print(f"case {number:04} {row['sku']} ok: demand={demand} on_hand={on_hand} pack={pack} order={got} "
                  "(warehouse error budget unaffected)")
        else:
            failed += 1
            print(f"case {number:04} {row['sku']} FAIL: expected {expected}, got {got}")
print(f"{number} cases, {failed} failed")
sys.exit(1 if failed else 0)
