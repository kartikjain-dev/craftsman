"""Reminder messages for tomorrow's appointments."""
import json
import os

from appointments import due, load


def message(entry):
    return f"Hello {entry['owner']}, {entry['pet']} is booked in tomorrow."


def load_sent(log_path):
    try:
        with open(log_path, encoding="utf-8") as handle:
            return set(json.load(handle))
    except FileNotFoundError:
        return set()


def save_sent(log_path, sent):
    draft = log_path + ".new"
    with open(draft, "w", encoding="utf-8") as handle:
        json.dump(sorted(sent), handle)
    os.replace(draft, log_path)


def unsent(book_path, sent, today):
    return [e for e in due(load(book_path), today) if e["id"] not in sent]


def preview(book_path, log_path, today):
    return [message(e) for e in unsent(book_path, load_sent(log_path), today)]


def send_reminders(book_path, log_path, today, gateway):
    """Send one message per appointment due, via gateway.send(phone, text)."""
    sent = load_sent(log_path)
    count = 0
    for entry in unsent(book_path, sent, today):
        gateway.send(entry["phone"], message(entry))
        sent.add(entry["id"])
        save_sent(log_path, sent)
        count += 1
    return count
