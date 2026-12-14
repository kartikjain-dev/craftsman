#!/usr/bin/env python3
"""State-machine checks for the craftsman hooks. Stdlib only.

    state_audit.py scan            hook JSON on stdin (Edit/Write/MultiEdit);
                                   prints what kinds of state write the edit makes,
                                   one per line, or nothing
    state_audit.py record <dir>    note that <dir>'s project was just audited
    state_audit.py due <dir>       print a reminder line when <dir>'s project is
                                   overdue for an audit (at most once a week)

Audit dates live in $CRAFTSMAN_CONFIG_DIR/state-audits.tsv (default
~/.claude/craftsman), one line per project root: path, last audit, last reminder
(epoch seconds; 0 = never). CRAFTSMAN_STATE_AUDIT_DAYS sets how old an audit may
get (default 30); 0 turns the reminder off.

Every change to the file is one read-modify-write under an exclusive lock on the
sidecar file state-audits.tsv.lock (see _transact), so concurrent sessions can't
drop each other's rows or both claim one reminder. That holds only among writers
that take the lock: craftsman 0.14.0 and earlier rewrite the same file without
it, so every account sharing one config directory has to upgrade together.
LOCK_WAIT bounds the wait for the lock, and when it runs out the update is
skipped (see _transact for which way that errs). It does not bound creating the
directory, opening the lock file or reading and writing the TSV, which can still
stall on a stalled filesystem.

A rewrite keeps every line it didn't change, with the same content and in the
same order. That includes lines it can't parse (malformed, or a later version's
format) and any columns after the third. A project that has any line it can't
parse is never updated, so a later version's data for it can't be overwritten
(see _transact). See _save for the exact order and for what happens to line
endings.

Every failure is silent: a hook must never break the session.
"""

import contextlib
import json
import os
import re
import subprocess
import sys
import time

DAY = 86400
NUDGE_EVERY = 7 * DAY
LOCK_WAIT = 1.0     # seconds a hook may wait for the store lock
LOCK_POLL = 0.02    # seconds between lock attempts

# What a state write looks like in an edit. Each pattern names one kind; the
# hook reports the kinds, not the lines, so the nudge stays short.
_STATE = r"(?:status|state|stage|phase|lifecycle)"
PATTERNS = [
    # status: 'running' / status = "done" / 'status': 'failed' / state = 'x'
    ("status write", re.compile(
        r"""(?ix) (?:\b|['"]) [a-z_]*""" + _STATE + r"""['"]? \s* (?:=|:|=>) \s* ['"][a-z_ -]{2,}['"]""")),
    # {'status': next.name} / .update({ status, ... }) — a quoted key or a
    # row write, whatever the value is
    ("status write", re.compile(
        r"""(?ix) ['"][a-z_]*""" + _STATE + r"""['"] \s* : \s* [\w(]
            | \b(?:update|insert|upsert|copyWith|copy) \s* \( \s* \{? [^;]{0,200}? (?<!\?\ ) (?<!\?) \b[a-z_]*(?:status|stage|phase)\b \s* [:,=}]""")),
    # status = Status.RUNNING / stage = Stage.Shipped (enum assignment)
    ("status write", re.compile(
        r"""(?x) \b[a-z_]*(?:status|stage|phase)\b \s* = \s* [A-Z]\w*\.[A-Za-z_]+""")),
    # SQL: CHECK (status in (...)), status text ... check, set status = , enum types
    ("status column or constraint", re.compile(
        r"""(?ix) check \s* \( \s* \(? \s* "?[a-z_]*""" + _STATE + r""""? \s* (?:in\b|=\s*any)
            | \b[a-z_]*""" + _STATE + r"""\b \s+ text\b [^;\n]* \bcheck\b
            | \bset \s+ "?[a-z_]*""" + _STATE + r""""? \s* = """)),
    ("lifecycle enum", re.compile(
        r"""(?ix) create \s+ type \s+ \S+ \s+ as \s+ enum
            | \benum \s+ \w*(?:status|state|stage|phase)\b
            | \benum \s+ class \s+ \w*(?:status|state|stage|phase)\b""")),
    # _saving = true / isBusy = false / inFlight = true
    ("busy flag", re.compile(
        r"""(?ix) \b_?(?:is_?)?(?:busy|saving|syncing|submitting|running|in_?flight|working|uploading|downloading)\b
            \s* = \s* (?:true|false|True|False)\b""")),
]

SKIP = re.compile(r"(?i)(\.(md|mdx|txt|rst|json|lock|ya?ml|svg)$|[._-](test|spec)\.|_test\.|/(tests?|__tests__|test_fixtures)/)")


def _edit_text(tool_input):
    parts = [tool_input.get("new_string"), tool_input.get("content")]
    for edit in tool_input.get("edits") or []:
        if isinstance(edit, dict):
            parts.append(edit.get("new_string"))
    return "\n".join(p for p in parts if isinstance(p, str))


def scan(data):
    tool_input = data.get("tool_input") or {}
    path = str(tool_input.get("file_path") or "").replace("\\", "/")
    if not path or SKIP.search(path):
        return []
    text = _edit_text(tool_input)
    kinds = []
    for kind, pattern in PATTERNS:
        if kind not in kinds and pattern.search(text):
            kinds.append(kind)
    return kinds


def project_root(directory):
    try:
        out = subprocess.run(
            ["git", "-C", directory, "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=5,
        )
        if out.returncode == 0 and out.stdout.strip():
            return os.path.realpath(out.stdout.strip())
    except Exception:
        pass
    return None


def _store():
    base = os.environ.get("CRAFTSMAN_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude", "craftsman")
    return os.path.join(base, "state-audits.tsv")


def _load():
    """Read the store: (rows, extra, lines, ambiguous).

    rows maps project root -> [last audit, last reminder]. extra maps root ->
    any columns after the third, as text. lines is every line in file order, as
    (key, content without its newline). key is the line's first column when the
    line has a tab and that column isn't empty, so a line that doesn't parse
    still belongs to its root. Otherwise key is None. Each line is parsed on
    its own (int(), as before): a line with a bad or odd field just stays
    unparsed and never stops other rows from loading. ambiguous is the set of
    roots that have at least one line that doesn't parse. When a root has
    several parseable lines, the last one counts.

    A missing file is an empty store. Any other failure to open, read or decode
    raises (OSError / ValueError), so a caller never mistakes a half-read file
    for the whole one.
    """
    rows, extra, lines, ambiguous = {}, {}, [], set()
    try:
        f = open(_store(), encoding="utf-8")
    except FileNotFoundError:
        return rows, extra, lines, ambiguous
    with f:
        for line in f:
            text = line.rstrip("\n")
            cols = text.split("\t")
            key = cols[0] if len(cols) > 1 and cols[0] else None
            lines.append((key, text))
            if key is None:
                continue
            try:
                audited, nudged = int(cols[1]), int(cols[2])
            except (IndexError, ValueError):
                ambiguous.add(key)
                continue
            rows[key] = [audited, nudged]
            extra[key] = cols[3:]
    return rows, extra, lines, ambiguous


def _save(rows, extra, lines, changed):
    """Replace the store atomically, rewriting only the roots in changed.

    Every other line is written back with its content unchanged and in its
    original order. A changed root that already has lines gets one row, in
    place of its last line, keeping that line's columns after the third. Its
    earlier duplicate lines are removed, so no updated root has two lines.
    changed never holds a root with a line that doesn't parse (_transact
    skips those transactions), so only parsed lines are ever replaced. A changed root with no
    line yet is added at the end (in sorted order when there are several).
    The file is written in text mode, so line endings come out native (CRLF on
    Windows), and the last line always ends in one. On failure the temp file
    is removed and the original store is left as it was.
    """
    def row(root):
        audited, nudged = rows[root]
        return "\t".join([root, str(audited), str(nudged), *extra.get(root, [])])

    last = {key: i for i, (key, _) in enumerate(lines) if key in changed}
    out = []
    for i, (key, text) in enumerate(lines):
        if key not in changed:
            out.append(text)
        elif last[key] == i and key in rows:
            out.append(row(key))
    out.extend(row(root) for root in sorted(changed) if root not in last and root in rows)

    path = _store()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            for text in out:
                f.write(text + "\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def _try_lock(fd):
    """Take the exclusive lock on fd without blocking; OSError when it's held."""
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(fd):
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    # POSIX: closing the descriptor releases the flock.


@contextlib.contextmanager
def _locked(wait=LOCK_WAIT):
    """Hold the store's exclusive lock; yields True when held, False on timeout.

    An OS lock (flock / msvcrt.locking) on a sidecar .lock file, not a
    create-if-absent lock file: the kernel drops it when its holder exits or is
    killed, so a crashed hook never leaves a stale lock to detect and break.
    The .lock file itself is never deleted (deleting it would let two processes
    lock two different files).
    """
    path = _store() + ".lock"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError:
        yield False
        return
    held = False
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                _try_lock(fd)
                held = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(LOCK_POLL)
        yield held
    finally:
        if held:
            try:
                _unlock(fd)
            except OSError:
                pass
        os.close(fd)


def _transact(change, default=None):
    """Run change(rows) as one locked read-modify-write and return its result.

    rows maps project root -> [last audit, last reminder]; change mutates it in
    place. The file is rewritten (atomic rename, so lock-free readers never see
    a partial file) only when rows changed, and then only the changed roots'
    lines change (see _save). Keep change short and free of I/O: it runs inside
    the lock every hook shares.

    When the lock can't be had within LOCK_WAIT, the store exists but can't be
    read in full, or the rewrite fails, the store is left as it was and default
    is returned. That errs toward losing this one update, never another
    project's row: a skipped record means a reminder may come again later, a
    skipped due means no reminder this session.

    A root with any line that doesn't parse (malformed, or a format this
    version doesn't know) is ambiguous. When change touches an ambiguous root,
    the whole transaction is skipped like a lock timeout: nothing is written
    and default is returned, so due gives no reminder and record doesn't land.
    That holds until the line is fixed or removed, or a version that
    understands it takes over. Its data is never overwritten, and no unstored
    reminder can repeat.
    """
    with _locked() as held:
        if not held:
            return default
        try:
            rows, extra, lines, ambiguous = _load()
        except (OSError, ValueError):
            return default
        before = {root: list(cols) for root, cols in rows.items()}
        result = change(rows)
        changed = {root for root in set(rows) | set(before) if rows.get(root) != before.get(root)}
        if changed & ambiguous:
            return default
        if changed:
            try:
                _save(rows, extra, lines, changed)
            except OSError:
                return default
        return result


def record(directory, now):
    root = project_root(directory)
    if not root:
        return

    def change(rows):
        rows[root] = [now, rows.get(root, [0, 0])[1]]

    _transact(change)


def due(directory, now):
    try:
        days = int(os.environ.get("CRAFTSMAN_STATE_AUDIT_DAYS", "30"))
    except ValueError:
        days = 30
    if days <= 0:
        return None
    root = project_root(directory)
    if not root:
        return None

    def claim(rows):
        # Check and claim in one transaction, so only one session gets it.
        audited, nudged = rows.get(root, [0, 0])
        if audited and now - audited < days * DAY:
            return None
        if nudged and now - nudged < NUDGE_EVERY:
            return None
        rows[root] = [audited, now]
        return audited

    audited = _transact(claim)
    if audited is None:
        return None
    name = os.path.basename(root)
    when = f"was last audited {(now - audited) // DAY} days ago" if audited else "has not been audited yet"
    return (
        f"State-machine check: {name} {when}. When the current task is done (or if the user asks for "
        f"a health check), offer /craftsman:state-machines; do not run it unasked. "
        f"This reminder comes at most once a week."
    )


def main(argv):
    if len(argv) < 2:
        return 0
    cmd, now = argv[1], int(time.time())
    if cmd == "scan":
        try:
            data = json.load(sys.stdin)
        except Exception:
            return 0
        for kind in scan(data if isinstance(data, dict) else {}):
            print(kind)
    elif cmd == "record" and len(argv) > 2:
        record(argv[2], now)
    elif cmd == "due" and len(argv) > 2:
        line = due(argv[2], now)
        if line:
            print(line)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Exception:
        sys.exit(0)
