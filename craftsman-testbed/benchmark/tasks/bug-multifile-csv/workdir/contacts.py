"""Contacts export/import."""
from csvio.reader import parse_line
from csvio.writer import to_line

HEADER = ["name", "company", "email"]


def export_contacts(contacts):
    """contacts: list of dicts with HEADER keys -> text."""
    lines = [to_line(HEADER)]
    lines += [to_line([c[k] for k in HEADER]) for c in contacts]
    return "\n".join(lines) + "\n"


def import_contacts(text):
    lines = [ln for ln in text.splitlines() if ln]
    header = parse_line(lines[0])
    return [dict(zip(header, parse_line(ln))) for ln in lines[1:]]
