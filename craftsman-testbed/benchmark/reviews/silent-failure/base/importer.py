"""Usage: python3 importer.py readings.csv data.json"""
import sys

from readings import parse_line
from store import save


def main(argv):
    source, target = argv
    with open(source, encoding="utf-8") as handle:
        rows = [parse_line(line) for line in handle if line.strip()]
    save(target, rows)
    print(f"imported {len(rows)} readings")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
