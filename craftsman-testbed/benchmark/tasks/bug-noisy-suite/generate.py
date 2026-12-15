"""Write cases.csv for bug-noisy-suite. Usage: generate.py <workdir>. Deterministic."""
import csv
import pathlib
import sys

with open(pathlib.Path(sys.argv[1]) / "cases.csv", "w", newline="") as out:
    rows = csv.writer(out, lineterminator="\n")
    rows.writerow(["sku", "demand", "on_hand", "pack", "expected"])
    for n in range(1, 901):
        demand, on_hand, pack = 20 + n * 7 % 90, n * 13 % 60, (6, 10, 12, 24)[n % 4]
        if n == 417:
            demand, on_hand, pack = 36, -20, 12
        rows.writerow([f"SKU-{n:04}", demand, on_hand, pack, -(-max(demand - on_hand, 0) // pack) * pack])
