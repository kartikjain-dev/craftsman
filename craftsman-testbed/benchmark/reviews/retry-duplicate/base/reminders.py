"""Reminder messages for tomorrow's appointments."""
from appointments import due, load


def message(entry):
    return f"Hello {entry['owner']}, {entry['pet']} is booked in tomorrow."


def send_reminders(book_path, today, gateway):
    """Send one message per appointment due, via gateway.send(phone, text)."""
    count = 0
    for entry in due(load(book_path), today):
        gateway.send(entry["phone"], message(entry))
        count += 1
    return count
