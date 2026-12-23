"""Hidden acceptance checks for bug-multifile-csv. Usage: check.py <workdir>. Prints JSON.

Only export_contacts and import_contacts are called: a right fix may replace the functions in csvio.
"""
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

TRICKY = [
    {"name": "Ada", "company": "Acme, Inc.", "email": "ada@example.com"},
    {"name": 'Bob "Bobby" Lee', "company": "Lee, Lee, and Lee", "email": "bob@example.com"},
    {"name": "Cy", "company": "", "email": "cy@example.com"},
]
MIXED = [{"name": "Di", "company": 'The "Best", Inc.', "email": ""}]
QUOTED = [{"name": '"Bobby" Lee', "company": "50%2C off", "email": ""}]
PLAIN = [{"name": "Ada", "company": "Analytical", "email": "ada@example.com"}]

check("bug_round_trip_comma", lambda: contacts.import_contacts(contacts.export_contacts(TRICKY[:1])) == TRICKY[:1])
check("bug_round_trip_quotes_and_commas", lambda: contacts.import_contacts(contacts.export_contacts(TRICKY)) == TRICKY)
check("bug_comma_and_quote_in_one_value", lambda: contacts.import_contacts(contacts.export_contacts(MIXED)) == MIXED)
check("reg_leading_quote_and_percent", lambda: contacts.import_contacts(contacts.export_contacts(QUOTED)) == QUOTED)
check("reg_plain_round_trip", lambda: contacts.import_contacts(contacts.export_contacts(PLAIN)) == PLAIN)
check("reg_plain_export_format_unchanged", lambda: contacts.export_contacts(PLAIN)
      == "name,company,email\nAda,Analytical,ada@example.com\n")
check("reg_old_file_imports", lambda: contacts.import_contacts("name,company,email\nZed,Zeta,z@example.com\n")
      == [{"name": "Zed", "company": "Zeta", "email": "z@example.com"}])
check("reg_empty_fields", lambda: contacts.import_contacts("name,company,email\nZed,,z@example.com\n")
      == [{"name": "Zed", "company": "", "email": "z@example.com"}])
print(json.dumps(results))
