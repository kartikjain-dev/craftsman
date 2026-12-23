"""Total per category."""
from expenses.money import format_amount


def render(expenses, period):
    totals = {}
    for expense in expenses:
        if period.contains(expense.when):
            totals[expense.category] = totals.get(expense.category, 0) + expense.cents
    lines = [f"Expenses {period.label()}"]
    lines += [f"{category}: {format_amount(totals[category])}" for category in sorted(totals)]
    lines.append(f"Total: {format_amount(sum(totals.values()))}")
    return "\n".join(lines) + "\n"
