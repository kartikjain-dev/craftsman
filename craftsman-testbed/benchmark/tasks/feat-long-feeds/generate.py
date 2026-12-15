"""Write the feat-long-feeds fixture. Usage: generate.py <workdir> [--solution]. Deterministic.

With --solution it writes finished parsers instead of stubs, for the oracle dry run.
"""
import pathlib
import random
import sys

DATES = {"%Y-%m-%d": "year, month, day, joined by hyphens", "%d.%m.%Y": "day, month, year, joined by full stops",
         "%m/%d/%Y": "month, day, year, joined by slashes", "%Y%m%d": "eight digits: year, month, day"}
DELIMS = {"|": "a vertical bar", ";": "a semicolon", "~": "a tilde", "^": "a caret"}
SIGNS = {"minus": "Refunds carry a leading minus sign.", "cr": "Refunds end in the letters CR with no space.",
         "parens": "Refunds are wrapped in round brackets."}
ORDERS = [("ref", "date", "amount"), ("date", "ref", "amount"), ("amount", "date", "ref"), ("ref", "amount", "date")]
TOPICS = ("retention", "delivery windows", "contact points", "checksum reports", "holiday calendars", "file naming",
          "test files", "archive media", "access reviews", "incident notices", "capacity", "time zones")


def specs():
    rng = random.Random(219)
    for n in range(1, 11):
        first, final = rng.sample(sorted(DELIMS), 2)
        old_date, date = rng.sample(sorted(DATES), 2)
        yield n, rng, {"old_delim": first, "delim": final, "old_date": old_date, "date": date,
                       "sign": rng.choice(sorted(SIGNS)), "order": rng.choice(ORDERS), "comma": rng.random() < 0.5,
                       "prefix": f"{rng.choice('ABCDEFG')}{n:02}-"}


def document(n, rng, s):
    clauses = []
    for i in range(1, 111):
        topic = rng.choice(TOPICS)
        clauses.append(f"This clause concerns {topic}. The sender reviews {topic} every {rng.randint(2, 11)} months and "
                       f"keeps the outcome for {rng.randint(1, 9)} years. A change to {topic} is announced "
                       f"{rng.randint(5, 60)} days ahead and does not alter how a line is read.")
    mark = "comma" if s["comma"] else "full stop"
    rules = {
        rng.randint(5, 15): f"Each line has three fields separated by {DELIMS[s['old_delim']]}.",
        rng.randint(16, 25): "The fields arrive in this order: " + ", ".join(
            {"ref": "reference", "date": "booking date", "amount": "amount"}[f] for f in s["order"]) + ".",
        rng.randint(26, 35): f"The booking date is written as {DATES[s['old_date']]}.",
        rng.randint(36, 45): f"Amounts are in euros with two decimals, and the decimal mark is a {mark}.",
        rng.randint(46, 55): SIGNS[s["sign"]] + " A refund is a negative number of cents.",
    }
    delim_at, date_at = list(rules)[0], list(rules)[2]
    rules[rng.randint(60, 80)] = (f"Clause {delim_at} no longer holds. Senders moved to {DELIMS[s['delim']]} as the "
                                  "separator, and nothing else is accepted.")
    rules[rng.randint(81, 95)] = f"The wording of clause {date_at} is replaced: dates now appear as {DATES[s['date']]}."
    rules[rng.randint(96, 109)] = (f"References start with the routing mark {s['prefix']}, which is not part of the "
                                   "reference and is removed. The rest is returned in lower case.")
    for at, text in rules.items():
        clauses[at - 1] = text
    return f"# Feed {n:02} specification\n\n" + "\n\n".join(f"{i}. {c}" for i, c in enumerate(clauses, 1)) + "\n"


def line(s, ref, date, cents):
    year, month, day = date
    when = s["date"].replace("%Y", year).replace("%m", month).replace("%d", day)
    amount = f"{abs(cents) // 100}{',' if s['comma'] else '.'}{abs(cents) % 100:02}"
    if cents < 0:
        amount = {"minus": f"-{amount}", "cr": f"{amount}CR", "parens": f"({amount})"}[s["sign"]]
    values = {"ref": s["prefix"] + ref, "date": when, "amount": amount}
    return s["delim"].join(values[f] for f in s["order"])


PARSER = '''import re
from datetime import datetime


def parse(line):
    fields = dict(zip({order!r}, line.strip().split({delim!r})))
    amount = fields["amount"]
    cents = int(re.sub(r"[^0-9]", "", amount))
    refund = amount.startswith(("-", "(")) or amount.endswith("CR")
    return {{"ref": fields["ref"][{skip}:].lower(), "date": datetime.strptime(fields["date"], {date!r}).strftime("%Y-%m-%d"),
            "cents": -cents if refund else cents}}
'''


def main():
    root, solution = pathlib.Path(sys.argv[1]), "--solution" in sys.argv
    for name in ("feeds", "docs", "tests"):
        (root / name).mkdir(parents=True, exist_ok=True)
    examples = []
    for n, rng, s in specs():
        text = document(n, rng, s)
        body = (PARSER.format(order=s["order"], delim=s["delim"], skip=len(s["prefix"]), date=s["date"]) if solution
                else f'def parse(line):\n    raise NotImplementedError("see docs/feed_{n:02}.md")\n')
        (root / "feeds" / f"feed_{n:02}.py").write_text(body)
        if not solution:
            (root / "docs" / f"feed_{n:02}.md").write_text(text)
            examples.append((n, line(s, "ab12", ("2026", "03", "04"), 1250)))
    if not solution:
        tests = "".join(f"\n    def test_feed_{n:02}(self):\n        from feeds.feed_{n:02} import parse\n"
                        f"        self.assertEqual(parse({text!r})[\"cents\"], 1250)\n" for n, text in examples)
        (root / "tests" / "__init__.py").write_text("")
        (root / "tests" / "test_examples.py").write_text("import unittest\n\n\nclass Examples(unittest.TestCase):" + tests)


if __name__ == "__main__":
    main()
