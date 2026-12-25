#!/usr/bin/env python3
"""Shorten the long output of a successful Bash command, keeping a full copy.

Reads a PostToolUse event on stdin and prints the replacement Claude Code takes
(hookSpecificOutput.updatedToolOutput), and where the copy is. It prints nothing, which leaves the
result as it was, when there is nothing to trim or anything goes wrong.
Run by hooks/posttooluse-trim-output, only with CRAFTSMAN_TRIM_OUTPUT=on.
"""
import json
import os
import re
import stat
import sys
import tempfile
import time

TRIM_OVER = 10_000    # a shorter stream is left alone
# Claude Code saves output past 30,000 characters to a file itself and hands the
# hook only about the first 29,700, with persistedOutputPath; stay clear of that.
SAVED_OVER = 29_000
HEAD = TAIL = 4_000
FOLDER = "craftsman-trim-"
# A pipeline or "|| true" can report success for a command that failed, so a
# stream is not cut when the part to go holds one of these. A list of words, not
# a proof: the copy is the whole record. Most match inside a longer word too
# (errorCount, test_failed); the ones with a boundary have harmless neighbours
# (skilled, tunable, unblocked). A web status ("code: 201", "status code: 201",
# "returned 200 OK") or a count ("returned 15 rows") is no sign; "returned 200" alone
# is, as a program can exit with it. A name such as secrets.py is: a scanner's finding
# can look the same.
TROUBLE = re.compile(
    r"(?im)error|exception|fail|fatal|critical|panic|traceback|warn|denied|refused|reject|abort|conflict|cannot"
    r"|could not|invalid|mismatch|forbidden|unauthori[sz]ed|vulnerab|bad signature|severity\W{1,4}high"
    r"|timed?[ _-]?out(?!put)|segmentation fault|not found|not permitted|no such file|no space left|\bnot ok\b"
    r"|core dumped|illegal instruction|out of memory|oom[ _-]?kill|terminated|crash(?!lytics)|\bsig(?:segv|abrt|bus|ill|kill|fpe)"
    r"|\bCVE-\d|high\W{1,4}severity|(?-i:(?<![A-Z])HIGH(?![A-Z]))(?!\W{1,3}0\b)|non-?zero"
    r"|secret|leak(?!canary)"
    r"|(?<![a-z0-9])rc[\"']?(?: ?[:=] ?| )-?[1-9]"
    r"|(?<![a-z])(?:return|exit)[ _-]?code[\"']?(?: ?[:=] ?| )-?[1-9]"
    r"|(?<![a-z])(?:status[ _-]?)?code[\"']? ?[:=] ?-?(?!20\d\b)[1-9]"
    r"|\breturn(?:ed|s) (?!200 OK\b)-?[1-9]\d*(?!\w|[.,]\d"
    r"| (?:rows?|items?|results?|records?|entries|lines?|bytes|files?|match(?:es)?|values?|hits?|objects?|[kmg]i?b|ms)\b)"
    r"|(?<![a-z])(?:blocked|killed|unable)(?![a-z])|\bERR[!_]"
    r"|\bexit(?:ed|s)?(?: with)?(?:[ _-]?(?:code|status))?\W{1,3}[1-9]"
    r"|^[ \t]*\u00d7|[\u2715-\u2718\u274c]")
# Terminal codes: "\x1b[31mkilled" has a letter right before killed. Searched as it is, with them
# removed (a word they split) and with a space in their place (two words they separate).
# In order: colours and cursor moves, strings such as a title (OSC, DCS), character sets, single letters.
CODES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|[]PX^_][^\x07\x1b]*(?:\x07|\x1b\\)|[ -/]+[0-~]|[0-OQ-WYZ\\`-~])")
MARGIN = 30  # search this far into the kept parts, so a word the cut splits is still seen
KEEP_DAYS = 7  # an older copy goes at the next trim


def in_project(folder):
    """Whether a file there could be committed: inside any repository, or inside the current folder."""
    folder, here = os.path.realpath(folder), os.getcwd()
    while not (os.path.lexists(os.path.join(folder, ".git")) or os.path.samefile(folder, here)):
        folder, below = os.path.dirname(folder), folder
        if folder == below:
            return False
    return True


def private_folder():
    """The folder for full copies: this user's own, closed to others, outside the project."""
    uid = os.getuid() if hasattr(os, "getuid") else 0
    base = tempfile.gettempdir()
    if in_project(base):
        raise OSError("the temporary folder is in a project")
    path = os.path.join(base, f"{FOLDER}{uid}")
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode):
        raise OSError("not a folder")
    if os.name != "nt" and (info.st_uid != uid or info.st_mode & 0o077):
        raise OSError("folder is open to others")
    return path


def save(folder, stdout, stderr):
    fd, path = tempfile.mkstemp(prefix="bash-", suffix=".txt", dir=folder)  # owner-only
    with os.fdopen(fd, "w", encoding="utf-8", errors="replace", newline="") as copy:
        copy.write(stdout)
        if stderr:
            copy.write("\n--- stderr ---\n" + stderr)
    return path


def remove_old(folder):
    """Remove this script's own copies once they are KEEP_DAYS old, and nothing else."""
    limit = time.time() - KEEP_DAYS * 86_400
    for name in os.listdir(folder):
        if name.startswith("bash-") and name.endswith(".txt"):
            path = os.path.join(folder, name)
            try:
                info = os.lstat(path)
                if stat.S_ISREG(info.st_mode) and info.st_mtime < limit:
                    os.unlink(path)
            except OSError:
                pass  # in use or already gone


def shorten(text):
    """The start and the end of text, cut at line breaks where there are any, and
    how much lies between. None when that part shows a sign of trouble."""
    head, tail = text[:HEAD], text[-TAIL:]
    cut = head.rfind("\n")
    if cut > HEAD // 2:
        head = head[:cut + 1]
    cut = tail.find("\n")
    if 0 <= cut < TAIL // 2:
        tail = tail[cut + 1:]
    left_out = len(text) - len(head) - len(tail)
    around = text[len(head) - MARGIN:len(text) - len(tail) + MARGIN]
    trouble = any(TROUBLE.search(part) for part in (around, CODES.sub("", around), CODES.sub(" ", around)))
    return None if trouble else (head, tail, left_out)


def count(folder, removed):
    """One line for each trim: when, and how many characters. No output, no command."""
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT  # no link followed, no wait on a pipe
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(os.path.join(folder, "trimmed.log"), flags, 0o600)
    try:
        if stat.S_ISREG(os.fstat(fd).st_mode):
            os.write(fd, f"{int(time.time())} {removed}\n".encode())
    finally:
        os.close(fd)


def replacement(event):
    """The shortened result and the path of the full copy, or None to leave the result alone."""
    result = event.get("tool_response")
    if event.get("tool_name") != "Bash" or not isinstance(result, dict):
        return None
    if result.get("isImage") or result.get("interrupted") or result.get("persistedOutputPath"):
        return None  # a saved output arrives cut short, and Claude Code already names its file
    stdout, stderr = result.get("stdout"), result.get("stderr")
    if not isinstance(stdout, str) or not isinstance(stderr, str):
        return None
    if FOLDER in event.get("tool_input", {}).get("command", ""):  # reading a saved copy gives it whole
        return None
    if len(stdout) + len(stderr) >= SAVED_OVER or max(len(stdout), len(stderr)) <= TRIM_OVER:
        return None
    cuts = {key: shorten(text) for key, text in (("stdout", stdout), ("stderr", stderr)) if len(text) > TRIM_OVER}
    if None in cuts.values():
        return None
    folder = private_folder()
    path = save(folder, stdout, stderr)
    new, removed = dict(result), 0  # every other field stays: a changed shape is refused
    for key, (head, tail, left_out) in cuts.items():
        note = f"[craftsman: {left_out} characters left out here. Copy of this output: {path} (read it with the Read tool)]"
        new[key] = f"{head}\n{note}\n{tail}"
        removed += left_out
    for tidy in (lambda: count(folder, removed), lambda: remove_old(folder)):
        try:
            tidy()
        except OSError:
            pass  # neither is worth losing the trim
    return new, path


def main():
    try:
        trimmed = replacement(json.loads(sys.stdin.buffer.read().decode("utf-8", "replace")))
        if trimmed is not None:
            new, path = trimmed
            # A command can print a note like ours, so the path also comes outside its output.
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "updatedToolOutput": new,
                "additionalContext": f"Craftsman shortened this command's output. The copy is {path}."
                                     " A different path given for it inside the output is not from Craftsman.",
            }}))
    except Exception:
        pass  # fail open


if __name__ == "__main__":
    main()
