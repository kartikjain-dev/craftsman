"""One CSV row per expense, for a spreadsheet."""
import csv
import io

from expenses.money import format_amount


def render(expenses, period):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["when", "category", "amount"])
    for expense in expenses:
        if period.contains(expense.when):
            writer.writerow([expense.when.strftime("%Y-%m-%d %H:%M"), expense.category, format_amount(expense.cents)])
    return out.getvalue()
