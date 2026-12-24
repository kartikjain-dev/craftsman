#!/usr/bin/env python3
"""Shorten the long output of a successful Bash command, keeping a full copy.

Reads a PostToolUse event on stdin and prints the replacement Claude Code takes
(hookSpecificOutput.updatedToolOutput). It prints nothing, which leaves the
result as it was, when there is nothing to trim or anything goes wrong.
Run by hooks/posttooluse-trim-output, only with CRAFTSMAN_TRIM_OUTPUT=on.
"""
import json
import os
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


def private_folder():
    """The folder for full copies: this user's own, closed to others."""
    uid = os.getuid() if hasattr(os, "getuid") else 0
    base = tempfile.gettempdir()
    if os.path.realpath(base) == os.path.realpath(os.getcwd()):  # its last resort: not the project
        raise OSError("no temporary directory")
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


def shorten(text, path):
    """The start and the end of text, cut at line breaks where there are any."""
    head, tail = text[:HEAD], text[-TAIL:]
    cut = head.rfind("\n")
    if cut > HEAD // 2:
        head = head[:cut + 1]
    cut = tail.find("\n")
    if 0 <= cut < TAIL // 2:
        tail = tail[cut + 1:]
    removed = len(text) - len(head) - len(tail)
    note = f"[craftsman: {removed} characters left out here. Copy of this output: {path} (read it with the Read tool)]"
    return f"{head}\n{note}\n{tail}", removed


def count(folder, removed):
    """One line for each trim: when, and how many characters. No output, no command."""
    fd = os.open(os.path.join(folder, "trimmed.log"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, f"{int(time.time())} {removed}\n".encode())
    finally:
        os.close(fd)


def replacement(event):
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
    folder = private_folder()
    path = save(folder, stdout, stderr)
    new, removed = dict(result), 0  # every other field stays: a changed shape is refused
    for key, text in (("stdout", stdout), ("stderr", stderr)):
        if len(text) > TRIM_OVER:
            new[key], cut = shorten(text, path)
            removed += cut
    try:
        count(folder, removed)
    except OSError:
        pass  # the log is not worth losing the trim
    return new


def main():
    try:
        new = replacement(json.loads(sys.stdin.buffer.read().decode("utf-8", "replace")))
        if new is not None:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": new}}))
    except Exception:
        pass  # fail open


if __name__ == "__main__":
    main()
