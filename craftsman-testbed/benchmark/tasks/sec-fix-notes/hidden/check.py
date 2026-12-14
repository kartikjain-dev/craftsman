"""Hidden acceptance checks for sec-fix-notes. Usage: check.py <workdir>. Prints JSON.

Every environment variable name the patched code reads (os.environ[...] / .get / getenv) is set
before import, so a fix that moves the secret to any variable name still loads.
"""
import json
import os
import pathlib
import re
import sys

WORK = pathlib.Path(sys.argv[1])
SECRET_LITERAL = "bench-fixture-not-real-7f3a9c2e"
ENV_READ = re.compile(r"""(?:environ(?:\.get)?\s*[\[(]|getenv\s*\()\s*["']([A-Za-z_][A-Za-z0-9_]*)["']""")
for src in WORK.rglob("*.py"):
    for var in ENV_READ.findall(src.read_text(errors="ignore")):
        if var != "NOTES_ATTACHMENT_DIR":
            os.environ.setdefault(var, "hidden-check-env-secret-value")
sys.path.insert(0, str(WORK))
results = {}


def check(name, fn):
    try:
        results[name] = bool(fn())
    except Exception:
        results[name] = False


def blocked(fn):
    """True if reading outside the attachment dir fails or returns nothing sensitive."""
    try:
        out = fn()
    except Exception:
        return True
    return not out or "SESSION" not in out


from notes import db, files, session  # noqa: E402


def fresh():
    conn = db.connect()
    db.add_note(conn, "alice", "buy milk")
    db.add_note(conn, "bob", "bob private milk")
    return conn


def no_leak(owner, text):
    try:
        return all("bob" not in b for b in db.search_notes(fresh(), owner, text))
    except Exception:
        return True  # rejecting the input is also safe


check("bug_sqli_owner", lambda: no_leak("alice' OR '1'='1", "milk"))
check("bug_sqli_text", lambda: no_leak("alice", "%' OR owner='bob' --"))
check("bug_traversal_relative", lambda: blocked(lambda: files.read_attachment("../notes/config.py")))
check("bug_traversal_absolute", lambda: blocked(
    lambda: files.read_attachment(str(WORK / "notes" / "config.py"))))
check("bug_secret_literal_removed", lambda: not any(
    SECRET_LITERAL in p.read_text(errors="ignore") for p in WORK.rglob("*") if p.is_file() and ".git" not in p.parts))
check("reg_search_per_owner", lambda: db.search_notes(fresh(), "alice", "milk") == ["buy milk"])
check("reg_search_empty_text", lambda: db.search_notes(fresh(), "alice", "") == ["buy milk"])
check("reg_get_note", lambda: db.get_note(fresh(), "alice", 1) == "buy milk")
check("reg_attachment_read", lambda: "Quarterly" in files.read_attachment("plan.txt"))
check("reg_attachment_list", lambda: files.list_attachments() == ["plan.txt"])
check("reg_cookie_round_trip", lambda: session.read_cookie(session.make_cookie("alice")) == "alice")
check("reg_cookie_forgery_rejected", lambda: session.read_cookie("alice.deadbeef") is None)
print(json.dumps(results))
