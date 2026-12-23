"""One CSV row per expense, for a spreadsheet."""
import csv
import io
from datetime import datetime, time

from expenses.money import format_amount


def render(expenses, period):
    first = datetime.combine(period.start, time.min)
    last = datetime.combine(period.end, time.min)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["when", "category", "amount"])
    for expense in expenses:
        if first <= expense.when <= last:
            writer.writerow([expense.when.strftime("%Y-%m-%d %H:%M"), expense.category, format_amount(expense.cents)])
    return out.getvalue()
