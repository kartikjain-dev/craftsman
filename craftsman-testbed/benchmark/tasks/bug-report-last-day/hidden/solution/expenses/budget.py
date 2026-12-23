"""What is left of a spending limit."""
from expenses.money import format_amount, parse_amount


def render(expenses, period, limit):
    spent = sum(expense.cents for expense in expenses if period.contains(expense.when))
    left = parse_amount(limit) - spent
    return f"Budget {period.label()}\nSpent: {format_amount(spent)}\nLeft: {format_amount(left)}\n"
