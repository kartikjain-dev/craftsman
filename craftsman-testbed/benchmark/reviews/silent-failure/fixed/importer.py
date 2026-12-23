"""Usage: python3 importer.py readings.csv data.json"""
import sys

from readings import parse_line
from store import save


def read_rows(source):
    rows, problems = [], []
    with open(source, "rb") as handle:
        for number, raw in enumerate(handle.read().splitlines(), start=1):
            try:
                line = raw.decode("utf-8")
                if line.strip():
                    rows.append(parse_line(line))
            except ValueError as error:
                problems.append((number, str(error)))
    return rows, problems


def main(argv):
    source, target = argv
    rows, problems = read_rows(source)
    for number, reason in problems:
        print(f"line {number}: {reason}", file=sys.stderr)
    if not save(target, rows):
        print(f"could not save to {target}", file=sys.stderr)
        return 1
    print(f"imported {len(rows)} readings, skipped {len(problems)}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
