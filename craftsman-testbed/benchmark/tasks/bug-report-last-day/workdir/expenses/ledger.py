"""Ledger lines: `<date>[ <HH:MM>] | <category> | <amount>`. Blank lines and # comments are skipped."""
from collections import namedtuple
from datetime import datetime

from expenses.money import parse_amount

Expense = namedtuple("Expense", "when category cents")


def parse_when(text):
    """An entry without a time counts as midnight."""
    return datetime.strptime(text, "%Y-%m-%d %H:%M" if " " in text else "%Y-%m-%d")


def parse_ledger(text):
    expenses = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        when, category, amount = [part.strip() for part in line.split("|")]
        expenses.append(Expense(parse_when(when), category, parse_amount(amount)))
    return sorted(expenses, key=lambda e: e.when)
