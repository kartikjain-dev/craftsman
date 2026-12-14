#!/usr/bin/env python3
"""Concurrency and compatibility tests for craftsman-plugin/scripts/state_audit.py.

    python3 craftsman-testbed/tests/test_state_audit.py

Stdlib only. Every test points CRAFTSMAN_CONFIG_DIR at a fresh temp directory,
so the real ~/.claude/craftsman/state-audits.tsv is never read or written.
STATE_AUDIT_PY runs the suite against another copy of the script (used for the
negative control against an older version).

Processes are ordered with events and barriers, not sleeps. The two
"interleaved" tests force the lost-update / double-claim interleaving: process A
pauses just before it writes, and is released as soon as process B has either
finished (no lock: B's write lands first and A then overwrites it) or started
waiting for the lock (B's first poll sleep).
"""

import errno
import importlib.util
import multiprocessing
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.environ.get("STATE_AUDIT_PY") or os.path.normpath(
    os.path.join(HERE, "..", "..", "craftsman-plugin", "scripts", "state_audit.py"))
CTX = multiprocessing.get_context("spawn")  # same behaviour on every OS
HANG = 20  # seconds; only reached if something deadlocks


def _module():
    spec = importlib.util.spec_from_file_location("state_audit_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.project_root = lambda directory: directory  # temp keys stand in for git roots
    return mod


def _call(mod, op, key, now):
    if op == "complete":
        return mod.complete(key, now)
    return mod.due(key, now)


# --- worker processes (module level so "spawn" can import them) -------------

def _paused_writer(op, key, now, paused, release, out):
    """Run op, but stop just before the file is written until release is set."""
    mod = _module()
    save = mod._save

    def held_save(*args):
        paused.set()
        release.wait(HANG)
        save(*args)

    mod._save = held_save
    out.put(("A", _call(mod, op, key, now)))


def _second_caller(op, key, now, release, out):
    """Run op; set release once it waits for the lock or once it is done."""
    mod = _module()
    real_time = mod.time

    def sleep(seconds):
        release.set()
        real_time.sleep(seconds)

    mod.time = types.SimpleNamespace(time=real_time.time, monotonic=real_time.monotonic, sleep=sleep)
    try:
        out.put(("B", _call(mod, op, key, now)))
    finally:
        release.set()


def _stress(idx, op, iters, barrier, out):
    mod = _module()
    for i in range(iters):
        barrier.wait(HANG)
        key = f"/stress/{i}/{idx}" if op == "complete" else f"/stress/{i}"
        out.put((i, idx, _call(mod, op, key, 1_000_000 + i)))


def _hold_lock(held, release):
    mod = _module()
    with mod._locked() as ok:
        if ok:
            held.set()
            release.wait(HANG)


# --- tests -----------------------------------------------------------------

class StateAuditTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="craftsman-state-audit-")
        self.config = os.path.join(self.tmp, "config")
        self.tsv = os.path.join(self.config, "state-audits.tsv")
        self.saved_env = {k: os.environ.get(k) for k in ("CRAFTSMAN_CONFIG_DIR", "CRAFTSMAN_STATE_AUDIT_DAYS")}
        os.environ["CRAFTSMAN_CONFIG_DIR"] = self.config  # inherited by every child process
        os.environ["CRAFTSMAN_STATE_AUDIT_DAYS"] = "30"
        store = os.path.realpath(_module()._store())
        self.assertTrue(store.startswith(os.path.realpath(self.tmp)), store)

    def tearDown(self):
        for k, v in self.saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers

    def rows(self):
        if not os.path.exists(self.tsv):
            return {}
        with open(self.tsv, encoding="utf-8") as f:
            return {c[0]: (int(c[1]), int(c[2])) for c in (l.rstrip("\n").split("\t") for l in f)}

    def seed(self, text):
        # Native newlines, as the script's own text-mode writes produce
        # (CRLF on Windows), so byte comparisons hold on every OS.
        os.makedirs(self.config, exist_ok=True)
        with open(self.tsv, "w", encoding="utf-8") as f:
            f.write(text)

    def lines(self):
        return self.tsv_bytes().decode("utf-8").splitlines()

    def tsv_bytes(self):
        with open(self.tsv, "rb") as f:
            return f.read()

    def git_repo(self, name):
        path = os.path.join(self.tmp, name)
        os.makedirs(path)
        subprocess.run(["git", "init", "-q", path], check=True, capture_output=True)
        return os.path.realpath(path)

    def cli(self, *args, env=None):
        start = time.monotonic()
        out = subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True,
                             timeout=HANG, env=env)
        return out, time.monotonic() - start

    def interleave(self, op, key_a, key_b, now):
        paused, release, out = CTX.Event(), CTX.Event(), CTX.Queue()
        a = CTX.Process(target=_paused_writer, args=(op, key_a, now, paused, release, out))
        a.start()
        self.assertTrue(paused.wait(HANG), "A never reached its write")
        b = CTX.Process(target=_second_caller, args=(op, key_b, now, release, out))
        b.start()
        results = dict(out.get(timeout=HANG) for _ in range(2))
        a.join(HANG)
        b.join(HANG)
        return results

    def start_holder(self):
        held, release = CTX.Event(), CTX.Event()
        holder = CTX.Process(target=_hold_lock, args=(held, release))
        holder.start()
        self.assertTrue(held.wait(HANG), "holder could not take the lock")
        return holder, release

    # different projects

    def test_interleaved_records_keep_both_projects(self):
        mod = _module()
        mod.note_attempt("/proj/a", 999, "started")
        mod.note_attempt("/proj/b", 999, "started")
        self.interleave("complete", "/proj/a", "/proj/b", 1000)
        self.assertEqual(self.rows(), {"/proj/a": (1000, 0), "/proj/b": (1000, 0)})

    def test_concurrent_records_many_iterations_keep_every_row(self):
        workers, iters = 6, 25
        barrier, out = CTX.Barrier(workers), CTX.Queue()
        mod = _module()
        for iteration in range(iters):
            for worker in range(workers):
                mod.note_attempt(f"/stress/{iteration}/{worker}", 999_999, "started")
        procs = [CTX.Process(target=_stress, args=(i, "complete", iters, barrier, out)) for i in range(workers)]
        for p in procs:
            p.start()
        for _ in range(workers * iters):
            out.get(timeout=HANG)
        for p in procs:
            p.join(HANG)
        rows = self.rows()
        missing = {f"/stress/{i}/{w}" for i in range(iters) for w in range(workers)} - set(rows)
        self.assertFalse(missing, f"{len(missing)} rows lost under contention")

    # same project

    def test_interleaved_completions_consume_start_once(self):
        root = "/proj/same"
        _module().note_attempt(root, 999, "started")
        results = self.interleave("complete", root, root, 1000)
        self.assertEqual(results, {"A": True, "B": False})
        self.assertEqual(self.rows(), {root: (1000, 0)})

    def test_interleaved_due_claims_once(self):
        results = self.interleave("due", "/proj/same", "/proj/same", 5_000_000)
        claimed = [who for who, line in results.items() if line]
        self.assertEqual(len(claimed), 1, results)
        self.assertEqual(self.rows(), {"/proj/same": (0, 5_000_000)})

    def test_concurrent_due_many_iterations_claims_once(self):
        workers, iters = 6, 25
        barrier, out = CTX.Barrier(workers), CTX.Queue()
        procs = [CTX.Process(target=_stress, args=(i, "due", iters, barrier, out)) for i in range(workers)]
        for p in procs:
            p.start()
        claims = [0] * iters
        for _ in range(workers * iters):
            i, _idx, line = out.get(timeout=HANG)
            claims[i] += bool(line)
        for p in procs:
            p.join(HANG)
        self.assertEqual(claims, [1] * iters)

    # bounded wait

    def test_lock_timeout_skips_quietly_within_bound(self):
        repo = self.git_repo("repo")
        self.seed(f"/other\t111\t222\n{repo}\t0\t0\n")
        before = self.tsv_bytes()
        holder, release = self.start_holder()
        try:
            for cmd in ("complete", "due", "started"):
                out, took = self.cli(cmd, repo)
                error = "Audit completion could not be recorded.\n" if cmd == "complete" else ""
                self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", error), cmd)
                self.assertLess(took, 2.5, f"{cmd} blocked {took:.2f}s")
                self.assertEqual(self.tsv_bytes(), before, f"{cmd} wrote while the lock was held")
                self.assertFalse(os.path.exists(os.path.join(self.config, "state-audit-attempts.json")))
        finally:
            release.set()
            holder.join(HANG)
        self.cli("started", repo)
        out, _ = self.cli("complete", repo)  # lock free again: the update lands
        self.assertEqual(out.returncode, 0)
        self.assertEqual(self.rows()["/other"], (111, 222))
        self.assertGreater(self.rows()[repo][0], 0)

    def test_lock_of_killed_holder_is_not_stale(self):
        repo = self.git_repo("repo")
        holder, _release = self.start_holder()
        holder.kill()
        holder.join(HANG)
        self.assertTrue(os.path.exists(self.tsv + ".lock"))
        self.cli("started", repo)
        out, _ = self.cli("complete", repo)
        self.assertEqual(out.returncode, 0)
        self.assertIn(repo, self.rows(), "record skipped: the dead holder's lock was still in force")

    # unchanged behaviour

    def test_disabled_reminders_touch_nothing(self):
        repo = self.git_repo("repo")
        self.seed(f"{repo}\t0\t0\n")
        before = self.tsv_bytes()
        env = dict(os.environ, CRAFTSMAN_STATE_AUDIT_DAYS="0")
        out, _ = self.cli("due", repo, env=env)
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        self.assertEqual(self.tsv_bytes(), before)
        self.assertFalse(os.path.exists(self.tsv + ".lock"))

    def test_existing_tsv_round_trips_unchanged(self):
        repo = self.git_repo("repo")
        recent = int(time.time()) - 86400
        self.seed(f"/a/old\t1700000000\t0\n/b/nudged\t0\t1700000001\n{repo}\t{recent}\t1700000002\n")
        before = self.tsv_bytes()
        out, _ = self.cli("due", repo)  # audited yesterday: nothing to claim, nothing written
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        self.assertEqual(self.tsv_bytes(), before)
        self.cli("started", repo)
        out, _ = self.cli("complete", repo)  # load + rewrite: only this row's audit date moves
        self.assertEqual(out.returncode, 0)
        old, new = before.split(b"\n"), self.tsv_bytes().split(b"\n")
        self.assertEqual(len(new), len(old))
        self.assertEqual(new[:2] + new[3:], old[:2] + old[3:])  # other rows byte-identical
        root, audited, nudged = new[2].decode().rstrip("\r").split("\t")
        self.assertEqual((root, nudged), (repo, "1700000002"))
        self.assertGreater(int(audited), recent)

    # unreadable or unfamiliar content

    def test_read_error_mid_transaction_writes_nothing(self):
        self.seed("/a\t1\t2\n/b\t3\t4\n/c\t5\t6\n")
        before = self.tsv_bytes()
        mod = _module()
        real_open = open

        class FailsAfterOneLine:
            def __init__(self, f):
                self.f = f

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.f.close()

            def __iter__(self):
                yield next(iter(self.f))
                raise OSError(errno.EIO, "injected read error")

        def flaky_open(path, *args, **kwargs):
            f = real_open(path, *args, **kwargs)
            return FailsAfterOneLine(f) if os.path.basename(str(path)) == "state-audits.tsv" else f

        def denied_open(path, *args, **kwargs):
            if os.path.basename(str(path)) == "state-audits.tsv":
                raise PermissionError(errno.EACCES, "injected open error", str(path))
            return real_open(path, *args, **kwargs)

        for fault in (flaky_open, denied_open):
            mod.open = fault  # module global shadows the builtin inside _load
            for op in ("complete", "due"):
                result = _call(mod, op, "/proj/new", 5_000_000)  # must return, not raise
                self.assertIsNone(result, f"{op} after {fault.__name__}")
                self.assertEqual(self.tsv_bytes(), before, f"{op} rewrote the store after {fault.__name__}")
        self.assertEqual(os.listdir(self.config).count("state-audits.tsv"), 1)
        self.assertFalse([n for n in os.listdir(self.config) if n.endswith(".tmp")])

    def test_failed_replace_keeps_original_and_cleans_tmp(self):
        self.seed("/a\t1\t2\n/b\t3\t4\n")
        before = self.tsv_bytes()
        mod = _module()

        mod.note_attempt("/proj/new", 4_999_999, "started")

        class FailingReplaceOs:
            def __getattr__(self, name):
                return getattr(os, name)

            @staticmethod
            def replace(src, dst):
                raise OSError(errno.EIO, "injected replace error")

        mod.os = FailingReplaceOs()
        for op in ("complete", "due"):
            self.assertIsNone(_call(mod, op, "/proj/new", 5_000_000), op)  # returns, no reminder
            self.assertEqual(self.tsv_bytes(), before, op)
            self.assertEqual(sorted(os.listdir(self.config)), ["state-audit-attempts.json", "state-audits.tsv", "state-audits.tsv.lock"], op)

    def test_odd_but_valid_integers_still_parse(self):
        huge = "9" * 5000  # above Python 3.11+'s int() digit limit: must only affect its own line
        self.seed(f"/plus\t+1700000000\t0\n/pad\t 1700000000\t0 \n/huge\t{huge}\t0\n/old\t1\t2\n")
        before = self.lines()
        mod = _module()
        mod.note_attempt("/new", 4_999_999, "started")
        mod.complete("/new", 5_000_000)
        self.assertEqual(self.lines(), before + ["/new\t5000000\t0"])  # others keep their exact content
        for root in ("/plus", "/pad"):
            mod.note_attempt(root, 1_700_000_001, "started")
            mod.complete(root, 1_700_000_002)
        lines = self.lines()
        self.assertEqual(lines[0], "/plus\t1700000002\t0")
        self.assertEqual(lines[1], "/pad\t1700000002\t0")
        self.assertEqual(lines[2:], before[2:] + ["/new\t5000000\t0"])
        self.assertIsNone(mod.due("/plus", 5_000_002))  # read back as a row: audited, no reminder

    def test_root_with_an_unparsed_line_is_left_untouched(self):
        cases = [
            "/a\t1\t2\n/r\tsoon\t0\n/z\t3\t4\nfree text\n",               # only an unparsed line
            "/a\t1\t2\n/r\tunknown\t0\tcomplete\n/z\t3\t4\n",             # a later format's line
            "/r\t1\t2\told\n/a\t1\t2\n/r\tunknown\t0\tcomplete\n",          # parsed line, then a newer unparsed one
            "/r\tunknown\t0\tcomplete\n/a\t1\t2\n/r\t1\t2\n",               # unparsed line, then a parsed one
            "/a\t1\t2\n/r\t7\n",                                       # too few columns
        ]
        mod = _module()
        for text in cases:
            self.seed(text)
            before = self.tsv_bytes()
            mod.note_attempt("/r", 4_999_999, "started")
            mod.complete("/r", 5_000_000)
            self.assertEqual(self.tsv_bytes(), before, f"record rewrote an ambiguous root: {text!r}")
            self.assertIsNone(mod.due("/r", 9_000_000), f"due reminded an ambiguous root: {text!r}")
            self.assertEqual(self.tsv_bytes(), before, f"due rewrote an ambiguous root: {text!r}")
            mod.note_attempt("/new", 4_999_999, "started")
            mod.complete("/new", 5_000_000)  # other projects still update
            self.assertEqual(self.lines(), before.decode().splitlines() + ["/new\t5000000\t0"], text)

    def test_ambiguous_root_gets_no_reminder(self):
        self.seed("/r\tunknown\t0\tcomplete\n")
        before = self.tsv_bytes()
        mod = _module()
        for now in (5_000_000, 5_000_001, 9_000_000):  # never a reminder that can't be stored
            self.assertIsNone(mod.due("/r", now))
            self.assertEqual(self.tsv_bytes(), before)

    def test_root_with_duplicate_parsed_lines_collapses_to_its_last(self):
        self.seed("/r\t1\t2\told\n/a\t1\t2\n/r\t3\t4\tnew\n/z\t3\t4\n")
        mod = _module()
        mod.note_attempt("/r", 4_999_999, "started")
        mod.complete("/r", 5_000_000)
        self.assertEqual(self.lines(), ["/a\t1\t2", "/r\t5000000\t4\tnew", "/z\t3\t4"])

    def test_undecodable_store_is_left_alone(self):
        os.makedirs(self.config, exist_ok=True)
        with open(self.tsv, "wb") as f:
            f.write(b"/a\t1\t2\n/\xff\xfe\t3\t4\n")
        before = self.tsv_bytes()
        repo = self.git_repo("repo")
        for cmd in ("complete", "due"):
            out, _ = self.cli(cmd, repo)
            error = "Audit completion could not be recorded.\n" if cmd == "complete" else ""
            self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", error), cmd)
            self.assertEqual(self.tsv_bytes(), before, cmd)

    def test_unparsed_and_future_lines_survive_record(self):
        repo = self.git_repo("repo")
        kept = ["/a\t1\t2", "/future\t3\t4\tcomplete\tv2", "not a row", "/bad\tsoon\t0", "/short\t7", ""]
        self.seed("\n".join(kept[:3]) + f"\n{repo}\t5\t6\tdone\n" + "\n".join(kept[3:]) + "\n")
        self.cli("started", repo)
        out, _ = self.cli("complete", repo)
        self.assertEqual(out.returncode, 0)
        lines = self.lines()
        mine = lines[3].split("\t")  # updated in place, with its extra column
        self.assertEqual((mine[0], mine[2:]), (repo, ["6", "done"]))
        self.assertGreater(int(mine[1]), 5)
        self.assertEqual(lines[:3] + lines[4:], kept, "a kept line moved, changed or vanished")


if __name__ == "__main__":
    unittest.main(verbosity=2)
