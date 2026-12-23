"""What is left of a spending limit."""
from datetime import timedelta

from expenses.money import format_amount, parse_amount
from expenses.period import Period


def render(expenses, period, limit):
    counted = Period(period.start, period.end + timedelta(days=1))
    spent = sum(expense.cents for expense in expenses if counted.contains(expense.when))
    left = parse_amount(limit) - spent
    return f"Budget {period.label()}\nSpent: {format_amount(spent)}\nLeft: {format_amount(left)}\n"
