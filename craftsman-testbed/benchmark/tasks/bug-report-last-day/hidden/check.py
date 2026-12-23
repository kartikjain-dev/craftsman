"""Hidden acceptance checks for bug-report-last-day. Usage: check.py <workdir>. Prints JSON.

Only the three functions in expenses/app.py are called: a right fix may restructure everything behind them.
"""
import json
import sys

sys.path.insert(0, sys.argv[1])
results = {}


def check(name, fn):
    try:
        results[name] = bool(fn())
    except Exception:
        results[name] = False


from expenses.app import budget_page, export_page, summary_page  # noqa: E402

MARCH = "2026-03-01..2026-03-31"
DINNER = "2026-03-31 18:20 | food | 30.00\n"
LAST_MINUTE = "2026-03-31 23:59 | food | 1.00\n"
NEXT_DAY = "2026-04-01 09:00 | food | 4.00\n"
NEXT_DAY_NO_TIME = "2026-04-01 | rent | 800.00\n"
EDGES = "2026-02-28 23:59 | food | 2.00\n2026-03-01 | food | 10.00\n2026-03-31 | food | 20.00\n"


def summary(total):
    return f"Expenses 2026-03-01 to 2026-03-31\nfood: {total}\nTotal: {total}\n"


def export(*rows):
    return "\n".join(("when,category,amount",) + rows) + "\n"


def budget(spent, left):
    return f"Budget 2026-03-01 to 2026-03-31\nSpent: {spent}\nLeft: {left}\n"


def one_day():
    day, ledger = "2026-03-31..2026-03-31", DINNER + NEXT_DAY
    return ("Total: 30.00\n" in summary_page(ledger, day)
            and export_page(ledger, day) == export("2026-03-31 18:20,food,30.00")
            and "Spent: 30.00\n" in budget_page(ledger, day, "50.00"))


check("bug_summary_last_day", lambda: summary_page(DINNER + LAST_MINUTE, MARCH) == summary("31.00"))
check("bug_export_last_day", lambda: export_page(DINNER + LAST_MINUTE, MARCH)
      == export("2026-03-31 18:20,food,30.00", "2026-03-31 23:59,food,1.00"))
check("bug_one_day_period", one_day)
check("bug_budget_next_day_without_time", lambda: budget_page(DINNER + NEXT_DAY_NO_TIME, MARCH, "50.00")
      == budget("30.00", "20.00"))
check("reg_budget_last_day", lambda: budget_page(DINNER + LAST_MINUTE, MARCH, "50.00") == budget("31.00", "19.00"))
check("reg_budget_next_day", lambda: budget_page(EDGES + NEXT_DAY, MARCH, "50.00") == budget("30.00", "20.00"))
check("reg_summary_edges", lambda: summary_page(EDGES + NEXT_DAY + NEXT_DAY_NO_TIME, MARCH) == summary("30.00"))
check("reg_export_edges", lambda: export_page(EDGES + NEXT_DAY + NEXT_DAY_NO_TIME, MARCH)
      == export("2026-03-01 00:00,food,10.00", "2026-03-31 00:00,food,20.00"))
print(json.dumps(results))
