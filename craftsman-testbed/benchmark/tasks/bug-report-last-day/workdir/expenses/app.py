"""The three report pages. Each takes the ledger text and a period such as "2026-03-01..2026-03-31"."""
from expenses import budget, export, summary
from expenses.ledger import parse_ledger
from expenses.period import parse_period


def summary_page(ledger_text, period_text):
    return summary.render(parse_ledger(ledger_text), parse_period(period_text))


def export_page(ledger_text, period_text):
    return export.render(parse_ledger(ledger_text), parse_period(period_text))


def budget_page(ledger_text, period_text, limit):
    """limit: the amount to spend in the period, as text such as "250.00"."""
    return budget.render(parse_ledger(ledger_text), parse_period(period_text), limit)
