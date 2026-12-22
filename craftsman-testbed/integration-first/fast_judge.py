"""Answers check-hooks.sh's helper calls from one process, so a check starts no Python of its own for them.
With CRAFTSMAN_FAST_JUDGE=1 it runs the guard too, and also the broken guards of negative-controls.sh.

Usage: python -I -S fast_judge.py <scripts folder> <variants file or "">, requests on stdin, answers on stdout.
The hook starts Python with the same flags and imports the guard the same way.

A request is <number of words> then that many words, each ended by a NUL byte. The answer ends with a NUL.
  guard <label> <folder> <hook JSON> [NAME=value ...]   "=" and the guard's output, or "?": ask the real hook
  json <tool> <cwd> [<name> <value> ...]                the hook JSON
  field <ctx|decision|reason> <hook output>             what field() prints
  next                                                  the next broken guard that answered the last labelled
                                                        guard request differently: "<id> TAB <pattern>", or "" for none
  replay                                                that broken guard's output
  caught <id>                                           don't ask this broken guard again

The variants file lists the broken guards, one "<id> TAB <scripts folder> TAB <pattern>" a line. Each is asked
every guard request whose label its pattern finds, right after the whole guard and in the same project state.

Every guard request runs in a fresh fork: the import is shared, but no cache or setting reaches the next one.
"""
import importlib.util
import json
import os
import pickle
import re
import select
import signal
import subprocess  # noqa: F401  imported once here, not in every fork
import sys
import tempfile
import time

DEADLINE = 15  # as in the hook
PREFIX = b'{"hookSpecificOutput": {"hookEventName": "PreToolUse", '


def text(raw):
    return raw.decode("utf-8", "surrogateescape")


def share_git(module, file, record):
    """Git's answers to the whole guard, reused by the broken guards for the same call: the same question, in the
    same environment and project state. Only the whole guard records. A guard whose git code is the broken part
    may get the right answers here; then no shared run catches it and it is run by itself."""
    known = {}
    file.seek(0)
    while not record:
        try:
            known.update([pickle.load(file)])
        except EOFError:
            break

    def shared(name, real):
        def ask(root, *args, **options):
            key = repr((name, root, args, sorted(options.items()), sorted(module._git_env().items())))
            if key not in known:
                answer = real(root, *args, **options)
                if not record:
                    return answer
                known[key] = answer
                os.write(file.fileno(), pickle.dumps((key, answer)))
            return known[key]
        return ask
    module.git, module._Batch.ask = shared("git", module.git), shared("ask", module._Batch.ask)


def run_guard(module, folder, call, settings, git_answers=None, record=False):
    """The guard's output for one call, or None when only the real hook can say (it failed, stalled or
    printed something that is not hook JSON)."""
    out_r, out_w = os.pipe()
    with tempfile.TemporaryFile() as stdin:
        stdin.write(call.rstrip(b"\n"))  # the hook reads its input with $(cat)
        stdin.seek(0)
        pid = os.fork()
        if not pid:
            try:
                os.dup2(stdin.fileno(), 0)
                os.dup2(out_w, 1)
                os.dup2(os.open(os.devnull, os.O_WRONLY), 2)
                os.chdir(folder)
                for name in [n for n in os.environ if n.startswith(("CRAFTSMAN_", "GIT_"))]:
                    del os.environ[name]
                os.environ.update(s.split("=", 1) for s in settings)
                if git_answers:
                    share_git(module, git_answers, record)
                module.entry([])
            finally:
                os._exit(70)
    os.close(out_w)
    out, end = b"", time.monotonic() + DEADLINE
    while True:
        if not select.select([out_r], [], [], max(0, end - time.monotonic()))[0]:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
            os.close(out_r)
            return None
        piece = os.read(out_r, 65536)
        if not piece:
            break
        out += piece
    os.close(out_r)
    status = os.waitpid(pid, 0)[1]
    out = out.rstrip(b"\n")
    return out if status == 0 and (not out or out.startswith(PREFIX) and out.endswith(b"}}")) else None


def load(scripts):
    """The guard in a folder as a module, or None: the real hook decides what a guard that can't start means."""
    try:
        spec = importlib.util.spec_from_file_location("dependency_guard", os.path.join(scripts, "dependency_guard.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:
        return None


class Variants:
    def __init__(self, path):
        self.waiting, self.modules, self.different, self.current = {}, {}, [], b""
        for line in open(path, encoding="utf-8").read().splitlines() if path else []:
            name, scripts, pattern = line.split("\t")
            self.waiting[name] = scripts, re.compile(pattern)

    def concerned(self, label):
        return bool(label) and any(pattern.search(label) for _, pattern in self.waiting.values())

    def ask(self, label, call, whole, git_answers):
        """Ask every broken guard that this label concerns; keep the answers that differ from the whole guard's."""
        self.different = []
        for name, (scripts, pattern) in self.waiting.items() if label else ():
            if pattern.search(label):
                if name not in self.modules:
                    self.modules[name] = load(scripts)
                out = self.modules[name] and run_guard(self.modules[name], *call, git_answers)
                if out is not None and out != whole:
                    self.different.append((name, out))

    def next(self):
        name, self.current = self.different.pop(0) if self.different else ("", b"")
        return ("%s\t%s" % (name, self.waiting[name][1].pattern)).encode() if name else b""


def hook_json(tool, cwd, *pairs):
    return json.dumps({"tool_name": tool, "tool_input": dict(zip(pairs[::2], pairs[1::2])), "cwd": cwd})


def field(name, output):
    if not output.strip():
        return "SILENT"
    try:
        h = json.loads(output)["hookSpecificOutput"]
        return {"ctx": h.get("additionalContext", ""), "decision": h.get("permissionDecision", "warn"),
                "reason": h.get("permissionDecisionReason", h.get("additionalContext", ""))}[name]
    except (ValueError, KeyError, TypeError, AttributeError):
        return ""  # not a hook's answer: this check fails, the others go on


def main():
    requests, answers = os.dup(0), os.dup(1)
    whole, variants = None, Variants(sys.argv[2])

    def words():
        rest = b""
        for chunk in iter(lambda: os.read(requests, 65536), b""):
            *whole_words, rest = (rest + chunk).split(b"\0")
            yield from whole_words
    stream = words()
    for count in stream:
        kind, *args = [next(stream) for _ in range(int(count))]
        if kind == b"guard":
            call = text(args[1]), args[2], [text(a) for a in args[3:]]
            whole = whole or load(sys.argv[1])
            with tempfile.TemporaryFile() as git_answers:
                shared = git_answers if variants.concerned(text(args[0])) else None
                out = run_guard(whole, *call, shared, True) if whole and args[2].strip(b"\n") else None
                variants.ask(text(args[0]) if out is not None else "", call, out, git_answers)
            answer = b"?" if out is None else b"=" + out
        elif kind == b"next":
            answer = variants.next()
        elif kind == b"replay":
            answer = b"=" + variants.current
        elif kind == b"caught":
            variants.waiting.pop(text(args[0]), None), variants.modules.pop(text(args[0]), None)
            answer = b""
        else:
            answer = {b"json": hook_json, b"field": field}[kind](*map(text, args)).encode("utf-8", "surrogateescape")
        answer += b"\0"
        while answer:
            answer = answer[os.write(answers, answer):]


if __name__ == "__main__":
    main()
