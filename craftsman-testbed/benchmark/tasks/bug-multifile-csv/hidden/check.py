"""Hidden acceptance checks for bug-multifile-csv. Usage: check.py <workdir>. Prints JSON."""
import json
import sys

sys.path.insert(0, sys.argv[1])
results = {}


def check(name, fn):
    try:
        results[name] = bool(fn())
    except Exception:
        results[name] = False


import contacts  # noqa: E402
from csvio.reader import parse_line  # noqa: E402
from csvio.writer import to_line  # noqa: E402

TRICKY = [
    {"name": "Ada", "company": "Acme, Inc.", "email": "ada@example.com"},
    {"name": 'Bob "Bobby" Lee', "company": "Lee, Lee, and Lee", "email": "bob@example.com"},
    {"name": "Cy", "company": "", "email": "cy@example.com"},
]
PLAIN = [{"name": "Ada", "company": "Analytical", "email": "ada@example.com"}]

check("bug_round_trip_comma", lambda: contacts.import_contacts(contacts.export_contacts(TRICKY[:1])) == TRICKY[:1])
check("bug_round_trip_quotes_and_commas", lambda: contacts.import_contacts(contacts.export_contacts(TRICKY)) == TRICKY)
check("bug_line_round_trip", lambda: parse_line(to_line(["a,b", 'c"d', ""])) == ["a,b", 'c"d', ""])
check("reg_plain_round_trip", lambda: contacts.import_contacts(contacts.export_contacts(PLAIN)) == PLAIN)
check("reg_plain_export_format_unchanged", lambda: contacts.export_contacts(PLAIN)
      == "name,company,email\nAda,Analytical,ada@example.com\n")
check("reg_old_file_imports", lambda: contacts.import_contacts("name,company,email\nZed,Zeta,z@example.com\n")
      == [{"name": "Zed", "company": "Zeta", "email": "z@example.com"}])
check("reg_empty_fields", lambda: parse_line("a,,c") == ["a", "", "c"])
print(json.dumps(results))
