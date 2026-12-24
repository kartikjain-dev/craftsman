#!/usr/bin/env python3
"""Offline fixture tests for the opt-in spec-verification skill and its scripts/spec_verify.py.

    python3 craftsman-testbed/tests/test_spec_verification.py

Stdlib only, no model, no network. Fixtures live in craftsman-testbed/spec-verification/; every
variant is written to a temp directory. The script is the deterministic part of the workflow; the
text checks pin the rules the skill, agents and commands hand to the model, and that the default
review and pipeline stay unchanged.
"""
import copy
import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "craftsman-plugin"
SCRIPT = PLUGIN / "skills" / "spec-verification" / "scripts" / "spec_verify.py"
SKILL = PLUGIN / "skills" / "spec-verification" / "SKILL.md"
FIXTURES = ROOT / "craftsman-testbed" / "spec-verification"
HEAD = "9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a07"
SEALED_AT = "2026-01-10T10:21:00Z"
DIFF = (FIXTURES / "change.diff").read_bytes()

sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPT.parent))
import spec_verify  # noqa: E402


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def flat(path):
    return " ".join(path.read_text(encoding="utf-8").split())


def apply(doc, ops):
    for op in ops or []:
        *parents, last = op["path"]
        target = doc
        for key in parents:
            target = target[key]
        if op["op"] == "set":
            target[last] = op["value"]
        elif op["op"] == "delete":
            del target[last]
        elif op["op"] == "append":
            target[last].append(op["value"])
        else:
            raise ValueError(op)
    return doc


def added(path):
    """The diff of one new one-line file."""
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\nindex 0000000..1111111\n--- /dev/null\n"
            f"+++ b/{path}\n@@ -0,0 +1 @@\n+x\n").encode()


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        path = self.dir / name
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return str(path)

    def cli(self, *args):
        out = subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True)
        return out.returncode, out.stdout + out.stderr

    def reconcile(self, intent, observed, rec, head=HEAD, diff=DIFF, extra=()):
        args = ["reconcile-check", self.write("intent.json", intent), self.write("observed.json", observed),
                self.write("rec.json", rec)]
        if head is not None:
            args += ["--head", head]
        if diff is not None:
            path = self.dir / "change.diff"
            path.write_bytes(diff)
            args += ["--diff", str(path)]
        args += extra
        return self.cli(*args)


class HappyPath(Case):
    def test_fixture_seal_is_reproducible(self):
        sealed = spec_verify.seal_receipt(fixture("observed.json"), sealed_at=SEALED_AT)
        self.assertEqual(sealed, fixture("observed.sealed.json"))

    def test_fixture_hashes_line_up(self):
        h = spec_verify.intent_hash(fixture("intent.json"))
        self.assertEqual(fixture("observed.json")["requirement_hash"], h)
        self.assertEqual(fixture("reconciliation.json")["intent_hash"], h)
        self.assertEqual(fixture("reconciliation.json")["observed_digest"],
                         fixture("observed.sealed.json")["seal"]["digest"])

    def test_eligible(self):
        code, out = self.cli("reconcile-check", str(FIXTURES / "intent.json"), str(FIXTURES / "observed.sealed.json"),
                             str(FIXTURES / "reconciliation.json"), "--head", HEAD,
                             "--diff", str(FIXTURES / "change.diff"))
        self.assertEqual(code, 0, out)
        self.assertIn("OUTCOME REQ-1 matched", out)
        self.assertIn("OUTCOME REQ-2 matched", out)
        self.assertIn("ELIGIBILITY eligible", out)
        self.assertIn("INDEPENDENCE simulated: one session, prompt-level separation only; not independent", out)
        self.assertIn("CONTAMINATION 1 recorded", out)
        self.assertIn("never marks Done, merges, deploys or activates", out)

    def test_a_place_may_carry_a_summary(self):
        observed, rec = fixture("observed.json"), fixture("reconciliation.json")
        observed["observed_spec"]["findings"][1]["evidence"] = ["src/reports/export.py:12-30: csv.writer, see RFC 4180: quoting"]
        rec["outcomes"][1]["evidence"] = ["src/reports/export.py:12: the writer"]
        observed = spec_verify.seal_receipt(observed, sealed_at=SEALED_AT)
        rec["observed_digest"] = observed["seal"]["digest"]
        code, out = self.reconcile(fixture("intent.json"), observed, rec, head=HEAD, diff=DIFF)
        self.assertEqual(code, 0, out)

    def test_a_test_result_can_not_hide_in_the_summary_of_a_place(self):
        for summary in (f"test:make test @{HEAD} -> exit 1", f"see test:make test @{HEAD} -> exit 1", "runtime:make -> failed",
                        f"test: make test @{HEAD} -> exit 1", "make test -> exit 1", "Test : make test -> failed",
                        "runtime : make -> failed", "make test ->EXIT=1", "make test -> exit code: 2",
                        "make test \u2192 exit 1",
                        "make test => exit status 1", "test:ci script -> exit 1", f"test: make test @{HEAD} failed",
                        f"test:make test @{HEAD} failed", f"test:make test @{HEAD} => exit 1", "runtime:make failed",
                        "e2e-test:make -> failed", "-test:make test -> failed", "test:make broke"):
            with self.subTest(summary):
                rec, observed = fixture("reconciliation.json"), spec_verify.seal_receipt(fixture("observed.json"), sealed_at=SEALED_AT)
                rec["observed_digest"] = observed["seal"]["digest"]
                rec["outcomes"][1]["evidence"] = [f"src/reports/export.py:12: {summary}"]
                code, out = self.reconcile(fixture("intent.json"), observed, rec, head=HEAD, diff=DIFF)
                self.assertNotIn(code, (0, 3), out)
                self.assertIn("evidence must be", out)

    def test_a_summary_may_name_a_test_without_holding_a_result(self):
        for summary in ("adds the test:ci script", "the runtime: field is read twice", "the test: any problem exits 1",
                        "maps None -> 0", "run() -> exit path", "latest: a -> b", "unit-test: a -> b",
                        "adds the `test:ci` script", "renames the test:unit:fast task", "the runtime:lint job",
                        "Runtime: O(n^2) -> O(n)", "the test: helper maps None -> 0",
                        "the test: fixture maps user -> password", "the test: proxy maps mode -> pass-through",
                        "the runtime: flag sets retries -> fail-fast"):
            with self.subTest(summary):
                self.assertTrue(spec_verify.evidence_ref(f"src/a.py:12: {summary}", "x"))

    def test_a_second_result_can_not_hide_in_a_test_or_runtime_entry(self):
        passed, second = f"test:make check @{HEAD} -> exit 0", f"test:make test @{HEAD} -> exit 1"
        for entry in (f"{passed}: {second}", f"{passed}: also make test -> exit 1", f"{passed}: runtime:make -> failed",
                      f"runtime:make smoke -> ok, {second}", f"runtime:make smoke, {second}", f"runtime:{second}",
                      f"runtime:make smoke =>ok; {second}", f"test:make test @{HEAD} ->exit 1; true @{HEAD} -> exit 0",
                      f"test:make test => exit 1; make lint @{HEAD} -> exit 0",
                      f"runtime:ci -> ran `test:make test @{HEAD}` -> exit 1", f"runtime:ci -> (test:make test @{HEAD}) -> failed",
                      f"runtime:ci -> test:make test @{HEAD}: -> exit 1", f"runtime:make smoke -> ok, test:make test @{HEAD} failed",
                      f"runtime:make smoke -> ok, test:make test @{HEAD} exit 1",
                      f"runtime:ci -> ok, test:make test @{HEAD} (exit 1)", f"runtime:ci -> ok, test:make test @{HEAD} - failed",
                      f"runtime:ci -> ok, test:make test @{HEAD} --> exit 1", f"runtime:ci -> ok, test:make test @{HEAD} and failed",
                      f"runtime:ci -> ok, test:make test@{HEAD} -> exit 1",
                      "src/a.py:12: the test: proxy says make test -> FAIL-closed",
                      f"test:make test @{HEAD} -> failed; make lint @{HEAD} -> exit 0",
                      f"test:make test -> FAILED; make lint @{HEAD} -> exit 0",
                      f"test:make test => passes; make lint @{HEAD} -> exit 0",
                      f"test:make test@{HEAD} -> failed; test:make lint @{HEAD} -> exit 0"):
            with self.subTest(entry):
                with self.assertRaises(spec_verify.Refused):
                    spec_verify.evidence_ref(entry, "x")

    def test_a_test_or_runtime_entry_may_still_describe_itself(self):
        passed = f"test:make check @{HEAD} -> exit 0"
        for entry in (f"{passed}: 33 passed, 1 skipped", f"{passed}: adds the test:ci script",
                      "runtime:npm run test:unit -> passed", "runtime:make smoke -> exit 0",
                      "runtime:GET /health -> 200 -> ready",
                      f"test:make test @{HEAD} -> exit 1: the log says @{HEAD} -> exit 0",
                      "runtime:./ci.sh -> unit test: 33 cases -> exit 0", "runtime:make help -> test:ci script -> exit 0",
                      "runtime:make smoke -> smoke test: all routes 200 -> passed",
                      f"{passed}: covers auth::test::rejects_empty",
                      f"{passed}: covers auth::test::expired: empty token -> fails",
                      f"runtime:npm run test:unit -> passed with ui-kit@{HEAD}",
                      f"runtime:npm run test:unit -> passed with ui-kit@{HEAD}, then deployed", f"test:npm run test:unit @{HEAD} -> exit 0",
                      f"test:npm run test:compat -- --ref=ui-kit@{HEAD} @{HEAD} -> exit 0",
                      f"test:pytest -k 'a->passthrough' @{HEAD} -> exit 0"):
            with self.subTest(entry):
                self.assertTrue(spec_verify.evidence_ref(entry, "x"))

    def test_a_very_long_evidence_entry_is_refused_before_it_is_matched(self):
        longest = "src/a.py:12: " + "x" * (2000 - len("src/a.py:12: "))
        self.assertTrue(spec_verify.evidence_ref(longest, "x"))
        for value in (longest + "x", "src/a.py:12: " + "test : " * 20000):
            with self.assertRaisesRegex(spec_verify.Refused, "longer than 2000"):
                spec_verify.evidence_ref(value, "x")

    def test_separate_sessions_are_labelled_as_claimed(self):
        rec = fixture("reconciliation.json")
        rec["provenance"].update(session="session-2", separation="separate-session")
        rec["builder"]["session"] = "session-3"
        code, out = self.reconcile(fixture("intent.json"), fixture("observed.sealed.json"), rec)
        self.assertEqual(code, 0, out)
        self.assertIn("claimed separate-session (self-reported, not verified)", out)

    def test_eligibility_is_not_a_confidence_average(self):
        observed = fixture("observed.json")
        for f in observed["observed_spec"]["findings"]:
            f["confidence"] = "high"
        observed["confidence"] = "high"
        rec = fixture("reconciliation.json")
        rec["outcomes"][1]["outcome"] = "partial"
        sealed = spec_verify.seal_receipt(observed, sealed_at=SEALED_AT)
        rec["observed_digest"] = sealed["seal"]["digest"]
        code, out = self.reconcile(fixture("intent.json"), sealed, rec)
        self.assertEqual(code, 3, out)
        self.assertIn("REASON REQ-2 is partial", out)


class SameParty(unittest.TestCase):
    def test_different_names_stay_different(self):
        for other in ("reviewer-agent-b", "reviewer-agent-a2", "reviewer agent a", "revieweragent-a", "reviewer-agent-\u0430"):
            self.assertFalse(spec_verify.same_party("reviewer-agent-a", other), other)
        self.assertFalse(spec_verify.same_party("code reviewer", "codereviewer"))

    def test_names_that_read_the_same_are_one_party(self):
        for other in ("REVIEWER\u2011AGENT-A", "reviewer\u2053agent-a", "reviewer\u2e5dagent-a", "reviewer-agent-a\ufff0"):
            self.assertTrue(spec_verify.same_party("reviewer-agent-a", other), ascii(other))
        self.assertTrue(spec_verify.same_party("code reviewer", "code\t reviewer\n"))


class NegativeFixtures(Case):
    def test_every_negative_case(self):
        cases = fixture("negative-cases.json")["cases"]
        self.assertGreaterEqual(len(cases), 25)
        for case in cases:
            with self.subTest(case=case["name"]):
                intent = apply(fixture("intent.json"), case.get("intent"))
                observed = apply(fixture("observed.json"), case.get("observed"))
                rec = apply(fixture("reconciliation.json"), case.get("reconciliation"))
                diff = DIFF + b"".join(added(p) for p in case.get("also_changed", []))
                observed["input_snapshot_hash"] = hashlib.sha256(diff).hexdigest()
                diff = {"none": None, "other": DIFF + added("src/reports/late.py")}.get(case.get("diff"), diff)
                resync = case.get("resync", True)
                if resync:
                    observed["requirement_hash"] = spec_verify.intent_hash(intent)
                    rec["intent_hash"] = spec_verify.intent_hash(intent)
                if not case.get("unsealed"):
                    observed = spec_verify.seal_receipt(observed, sealed_at=SEALED_AT)
                    if resync:
                        rec["observed_digest"] = observed["seal"]["digest"]
                    apply(observed, case.get("sealed"))
                code, out = self.reconcile(intent, observed, rec, head=case.get("head", HEAD), diff=diff)
                self.assertEqual(code, case["exit"], out)
                self.assertIn(case["expect"], out)
                self.assertNotIn("ELIGIBILITY eligible", out)


class HighRisk(Case):
    TEST = b"def test_req_1():\n    assert export().name == 'report.csv'\n"

    def files(self):
        intent = fixture("intent.json")
        intent["risk_tier"] = "high"
        observed, rec = fixture("observed.json"), fixture("reconciliation.json")
        path = self.dir / "root" / "tests" / "reports" / "test_export.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.TEST)
        design = {
            "schema": "craftsman.test-design.v1", "run_id": "run-demo", "role_id": "test-designer-1",
            "role": "test-designer", "repo": observed["repo"], "base_sha": observed["base_sha"],
            "provenance": {"identity": "designer-agent-d", "session": "session-1", "host": "claude-code",
                           "separation": "simulated"},
            "intent_hash": spec_verify.intent_hash(intent),
            "tests": [{"id": "T1", "requirement_id": "REQ-1", "command": "pytest -k req_1"},
                      {"id": "T2", "requirement_id": "REQ-2", "command": "pytest -k req_2"}],
            "files": [{"path": "tests/reports/test_export.py", "digest": hashlib.sha256(self.TEST).hexdigest()}],
            "finished_at": "2026-01-10T08:20:00Z"}
        for i, outcome in enumerate(rec["outcomes"]):
            outcome["evidence"] = [f"test:pytest -k req_{i + 1} @{HEAD} -> exit 0: 3 passed"]
        return intent, observed, rec, design

    def check(self, mutate=None, sealed_at="2026-01-10T08:30:00Z", after=None, root=True, tests=True):
        intent, observed, rec, design = self.files()
        if mutate:
            mutate(rec, design)
        design = spec_verify.seal_receipt(design, sealed_at=sealed_at)
        if after:
            after(design)
        observed["requirement_hash"] = rec["intent_hash"] = spec_verify.intent_hash(intent)
        observed = spec_verify.seal_receipt(observed, sealed_at=SEALED_AT)
        rec["observed_digest"] = observed["seal"]["digest"]
        extra = ["--tests", self.write("tests.json", design)] if tests else []
        if root is not False:
            extra += ["--test-root", str(self.dir / "root") if root is True else root]
        return self.reconcile(intent, observed, rec, extra=extra)

    def test_eligible_with_sealed_tests(self):
        code, out = self.check()
        self.assertEqual(code, 0, out)
        self.assertIn("ELIGIBILITY eligible", out)

    def test_test_files_must_be_checked(self):
        code, out = self.check(root=False)
        self.assertEqual(code, 3, out)
        self.assertIn("REASON sealed test files not checked", out)

    def test_refused(self):
        def put(where, *path_value):
            def run(rec, design):
                *path, last, value = path_value
                target = {"rec": rec, "design": design}[where]
                for key in path:
                    target = target[key]
                target[last] = value
            return run
        def drop_tests(rec, design):
            del design["tests"][1]
        cases = {
            "tests sealed after the build started": dict(sealed_at="2026-01-10T09:00:00Z"),
            "the test designer must not be the builder": dict(
                mutate=put("design", "provenance", "identity", "Builder-Agent-C")),
            "the test designer must not be the blind reviewer": dict(mutate=put("design", "role_id", "blind-reviewer-1")),
            "one session claimed as independent": dict(
                mutate=put("design", "provenance", "separation", "separate-session")),
            "designed from a different intent hash": dict(mutate=put("design", "intent_hash", "3" * 64)),
            "tests.base_sha does not match": dict(mutate=put("design", "base_sha", "c" * 40)),
            "without a designed test: REQ-2": dict(mutate=drop_tests),
            "is not a requirement in the intent": dict(mutate=put("design", "tests", 1, "requirement_id", "REQ-9")),
            "changed after the test design was sealed": dict(mutate=put("design", "files", 0, "digest", "4" * 64)),
            "the test design was changed after sealing": dict(
                after=lambda d: d["tests"][0].update(command="true")),
            "needs the result of a sealed requirements-first test": dict(
                mutate=put("rec", "outcomes", 0, "evidence", [f"test:true @{HEAD} -> exit 0"])),
            "a cited test failed": dict(
                mutate=put("rec", "outcomes", 0, "evidence", [f"test:pytest -k req_1 @{HEAD} -> exit 1"])),
            "high risk needs the sealed test design": dict(tests=False),
        }
        for expect, args in cases.items():
            with self.subTest(expect):
                code, out = self.check(**args)
                self.assertEqual(code, 2, out)
                self.assertIn(expect, out)

    def test_an_empty_test_root_is_refused(self):
        code, out = self.check(root="")
        self.assertEqual(code, 2, out)
        self.assertIn("--test-root is empty", out)

    def test_a_skipped_sealed_test_is_not_a_match(self):
        def add(rec, design):
            design["tests"].append({"id": "T3", "requirement_id": "REQ-1", "command": "pytest -k req_1_negative"})
        code, out = self.check(mutate=add)
        self.assertEqual(code, 2, out)
        self.assertIn("matched without the result of the sealed test 'pytest -k req_1_negative'", out)

    def test_a_sealed_command_leaves_room_for_the_longest_result(self):
        room = 2000 - len(f"test: @{'0' * 64} -> exit 255")
        for length, want in ((room, 0), (room + 1, 2)):
            design = self.files()[3]
            design["tests"][0]["command"] = "x" * length
            code, out = self.cli("validate-tests", self.write("t.json", design))
            self.assertEqual(code, want, out[-200:])

    def test_validate_tests_refuses(self):
        for name, change in {"absolute path": {"files": [{"path": "/etc/x", "digest": "4" * 64}]},
                             "escaping path": {"files": [{"path": "tests/../../x", "digest": "4" * 64}]},
                             "command that can't be cited": {"tests": [{"id": "T1", "requirement_id": "REQ-1",
                                                                         "command": f"x @{HEAD} -> exit 0: ok"}]},
                             "wrong role": {"role": "builder"}, "no files": {"files": []}}.items():
            with self.subTest(name):
                code, out = self.cli("validate-tests", self.write("t.json", {**self.files()[3], **change}))
                self.assertEqual(code, 2, out)
        code, out = self.cli("validate-tests", self.write("t.json", self.files()[3]))
        self.assertEqual(code, 0, out)

    def test_tests_are_refused_below_high_risk(self):
        code, out = self.reconcile(fixture("intent.json"), fixture("observed.sealed.json"), fixture("reconciliation.json"),
                                   extra=["--test-root", str(self.dir)])
        self.assertEqual(code, 2, out)
        self.assertIn("belong to high risk", out)


class PinnedDiff(Case):
    def test_paths_from_real_git_diffs(self):
        self.assertEqual(spec_verify.changed_paths(DIFF), {"src/reports/export.py", "src/reports/views.py"})
        repo = self.dir / "repo"
        repo.mkdir()

        def git(*args):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                                   "-c", "core.hooksPath=/dev/null", *args], cwd=repo, check=True, capture_output=True).stdout
        git("init", "-q")
        for name in ("old.txt", "gone.txt", "mode.sh", "two words.txt", "caf\u00e9.txt", "body.sql"):
            (repo / name).write_text(f"-- {name}\n" * 8, encoding="utf-8")
        (repo / "pic.bin").write_bytes(b"\0\1")
        git("add", "."), git("commit", "-qm", "one")
        git("mv", "old.txt", "new.txt")
        (repo / "gone.txt").unlink()
        (repo / "two words.txt").write_text("changed", encoding="utf-8")
        (repo / "caf\u00e9.txt").write_text("changed", encoding="utf-8")
        (repo / "pic.bin").write_bytes(b"\0\2")
        # Removed and added lines that look like file headers must not name a file.
        (repo / "body.sql").write_text("++ b/fake.py\ndiff --git a/fake.py b/fake.py\n", encoding="utf-8")
        # The mode is set in the index, because Windows has no executable bit on files.
        git("add", "-A"), git("update-index", "--chmod=+x", "mode.sh"), git("commit", "-qm", "two")
        diff = git("diff", "--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/", "-M",
                   "HEAD~1", "HEAD")
        self.assertEqual(spec_verify.changed_paths(diff), {"old.txt", "new.txt", "gone.txt", "mode.sh", "two words.txt",
                                                           "caf\u00e9.txt", "pic.bin", "body.sql"})

    def test_not_a_plain_diff_is_refused(self):
        for name, data in {"empty": b"", "prose": b"The change adds an export.\n", "section without a name": DIFF + b"diff --git x.sh x.sh\nold mode 100644\nnew mode 100755\n",
                           "cut off": DIFF.rsplit(b"\n", 2)[0],
                           "extra text": DIFF + b"+++ hello\n", "no prefix": DIFF.replace(b" b/", b" ").replace(b" a/", b" "),
                           }.items():
            with self.subTest(name):
                path = self.dir / "d.diff"
                path.write_bytes(data)
                code, out = self.cli("hash-input", str(path))
                self.assertEqual(code, 2, out)

    def test_hash_input_is_the_sha256_of_the_bytes(self):
        code, out = self.cli("hash-input", str(FIXTURES / "change.diff"))
        self.assertEqual((code, out.strip()), (0, hashlib.sha256(DIFF).hexdigest()))


class ScriptCommands(Case):
    def test_a_seal_is_the_sha256_of_the_sealed_text(self):
        sealed = FIXTURES / "observed.sealed.json"
        out = subprocess.run([sys.executable, "-B", str(SCRIPT), "sealed-text", str(sealed)], capture_output=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(hashlib.sha256(out.stdout).hexdigest(), json.loads(sealed.read_text())["seal"]["digest"])
        self.assertEqual(self.cli("sealed-text", str(FIXTURES / "observed.json"))[0], 2)

    def test_hash_intent_is_stable_and_ignores_the_stored_hash(self):
        intent = fixture("intent.json")
        code, out = self.cli("hash-intent", self.write("i.json", intent))
        self.assertEqual(code, 0, out)
        frozen = dict(intent, intent_hash=out.strip())
        code2, out2 = self.cli("hash-intent", self.write("i2.json", frozen))
        self.assertEqual((code2, out2.strip()), (0, out.strip()))
        reordered = json.loads(json.dumps(intent), object_pairs_hook=lambda kv: dict(reversed(kv)))
        self.assertEqual(spec_verify.intent_hash(reordered), out.strip())

    def test_a_changed_ticket_gives_a_new_hash(self):
        intent = fixture("intent.json")
        changed = copy.deepcopy(intent)
        changed["requirements"][1]["acceptance_criteria"].append("Tabs are quoted too")
        self.assertNotEqual(spec_verify.intent_hash(intent), spec_verify.intent_hash(changed))

    def test_validate_intent_refuses(self):
        bad = {
            "unknown field": lambda i: i.update(owner="me"),
            "missing field": lambda i: i.pop("non_goals"),
            "duplicate id": lambda i: i["requirements"].append(copy.deepcopy(i["requirements"][0])),
            "no acceptance criteria": lambda i: i["requirements"][0].update(acceptance_criteria=[]),
            "bad tier": lambda i: i.update(risk_tier="critical"),
            "absolute scope": lambda i: i.update(approved_scope=["/etc/"]),
            "no requirements": lambda i: i.update(requirements=[]),
        }
        for name, mutate in bad.items():
            with self.subTest(name):
                intent = fixture("intent.json")
                mutate(intent)
                code, out = self.cli("validate-intent", self.write("i.json", intent))
                self.assertEqual(code, 2, out)
                self.assertIn("REFUSED", out)

    def test_validate_receipt_refuses(self):
        bad = {
            "short sha": lambda r: r.update(head_sha="9a8b7c6"),
            "upper-case sha": lambda r: r.update(head_sha=HEAD.upper()),
            "same base and head": lambda r: r.update(base_sha=r["head_sha"]),
            "finished before started": lambda r: r.update(finished_at="2026-01-10T09:00:00Z"),
            "local time": lambda r: r.update(started_at="2026-01-10 10:00"),
            "evidence without a line": lambda r: r["observed_spec"]["findings"][0].update(evidence=["src/a.py"]),
            "absolute evidence path": lambda r: r["observed_spec"]["findings"][0].update(evidence=["/src/a.py:3"]),
            "runtime without a result": lambda r: r["observed_spec"]["findings"][0].update(evidence=["runtime:make test"]),
            "observed without evidence": lambda r: r["observed_spec"]["findings"][0].update(evidence=[]),
            "test result from another commit": lambda r: r["observed_spec"]["findings"][0].update(
                evidence=["test:make test @" + "b" * 40 + " -> exit 0"]),
            "unknown without a check": lambda r: r["observed_spec"]["findings"][3].pop("check"),
            "label outside the vocabulary": lambda r: r["observed_spec"]["findings"][0].update(label="guessed"),
            "wrong role": lambda r: r.update(role="reviewer"),
            "bad requirement hash": lambda r: r.update(requirement_hash="REQ-1,REQ-2"),
            "unknown provenance field": lambda r: r["provenance"].update(model="x"),
            "bad separation": lambda r: r["provenance"].update(separation="independent"),
            "duplicate finding id": lambda r: r["observed_spec"]["findings"].append(
                copy.deepcopy(r["observed_spec"]["findings"][0])),
        }
        for name, mutate in bad.items():
            with self.subTest(name):
                receipt = fixture("observed.json")
                mutate(receipt)
                code, out = self.cli("validate-receipt", self.write("r.json", receipt))
                self.assertEqual(code, 2, out)
                self.assertIn("REFUSED", out)

    def test_seal_writes_once_and_never_reseals(self):
        src = self.write("observed.json", fixture("observed.json"))
        target = self.dir / "sealed.json"
        code, out = self.cli("seal", src, "--out", str(target))
        self.assertEqual(code, 0, out)
        sealed = json.loads(target.read_text(encoding="utf-8"))
        when = datetime.datetime.strptime(sealed["seal"]["sealed_at"], "%Y-%m-%dT%H:%M:%SZ")
        self.assertLess(abs((datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - when).total_seconds()), 300)
        self.assertEqual(self.cli("validate-receipt", str(target))[0], 0)
        code, out = self.cli("seal", src, "--out", str(target))
        self.assertEqual(code, 2, out)
        self.assertIn("never overwrites", out)
        code, out = self.cli("seal", str(target))
        self.assertEqual(code, 2, out)
        self.assertIn("already sealed", out)

    def test_seal_to_stdout(self):
        code, out = self.cli("seal", self.write("observed.json", fixture("observed.json")))
        self.assertEqual(code, 0, out)
        self.assertIn('"seal"', out)

    def test_malformed_input_is_refused_not_crashed(self):
        with tempfile.TemporaryDirectory() as d:
            deep = Path(d) / "deep.json"
            deep.write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
            dup = Path(d) / "dup.json"
            dup.write_text('{"schema": "a", "schema": "b"}', encoding="utf-8")
            for path in (deep, dup):
                code, out = self.cli("validate-intent", str(path))
                self.assertEqual(code, 2, out)
                self.assertIn("REFUSED", out)

    def test_unreadable_input_is_refused(self):
        bad = self.dir / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        for cmd in ("validate-intent", "validate-receipt", "hash-intent"):
            self.assertEqual(self.cli(cmd, str(bad))[0], 2)
        self.assertEqual(self.cli("validate-intent", str(self.dir / "missing.json"))[0], 2)

    def test_stdlib_only_and_no_side_effects(self):
        source = SCRIPT.read_text(encoding="utf-8")
        imports = set(re.findall(r"^(?:import|from) (\w+)", source, re.M))
        self.assertLessEqual(imports, {"argparse", "datetime", "hashlib", "json", "re", "sys", "pathlib",
                                       "unicodedata"})
        for word in ("subprocess", "urllib", "socket", "os.system", "http"):
            self.assertNotIn(word, source)


class DocsKeepDefaults(unittest.TestCase):
    def test_skill_frontmatter_and_staged_workflow(self):
        text = SKILL.read_text(encoding="utf-8")
        meta = re.match(r"---\nname: (.*)\ndescription: (.*)\n---\n", text)
        self.assertIsNotNone(meta)
        self.assertEqual(meta.group(1), "spec-verification")
        body = " ".join(text.split())
        for phrase in ("opt-in", "hypothesis", "never replaces", "Freeze intent", "Seal", "Reveal", "Reconcile",
                       "sealed requirements-first test design", "No silent downgrade",
                       "At most two repairs per gate", "identical head or report is not progress",
                       "re-authoriz", "never marks Done, merges, deploys, spends or activates",
                       "observed", "inferred", "unknown"):
            self.assertIn(phrase, body)

    def test_skill_states_the_one_session_limit_and_threat_model(self):
        body = " ".join(SKILL.read_text(encoding="utf-8").split())
        self.assertIn("a simulation, not independence", body)
        self.assertIn("record contamination rather than claim blindness", body)
        for threat in ("Contaminated context", "Malicious repository instructions", "Stale head",
                       "Forged reviewer identity", "Copied builder narrative", "ticket or PR metadata",
                       "Hidden test leakage", "Weak or misleading existing tests", "Unauthorized side effects"):
            self.assertIn(threat, body)

    def test_reviewer_and_tester_modes_are_opt_in(self):
        reviewer = flat(PLUGIN / "agents" / "reviewer.md")
        self.assertIn("## Blind mode (opt-in)", reviewer)
        self.assertIn("never fetch PR or ticket metadata", reviewer)
        self.assertIn("Without that request, review as above", reviewer)
        # the default reviewer contract is untouched
        for rule in ("BLOCKING: N", "## Severity definitions", "Report every finding you see"):
            self.assertIn(rule, reviewer)
        tester = flat(PLUGIN / "agents" / "tester.md")
        self.assertIn("## Requirements-first mode (opt-in)", tester)
        self.assertIn("without reading the candidate code", tester)
        self.assertIn("## Characterization mode", tester)

    def test_commands_default_to_legacy_behaviour(self):
        review = flat(PLUGIN / "commands" / "review.md")
        self.assertIn("--blind", review)
        self.assertIn("Without `--blind`", review)
        self.assertIn("Do not edit files", review)
        orchestrate = flat(PLUGIN / "commands" / "orchestrate.md")
        self.assertIn("--risk", orchestrate)
        self.assertIn("Without the flag, the pipeline is unchanged", orchestrate)
        self.assertIn("Repair at most twice per gate", orchestrate)
        orchestrator = flat(PLUGIN / "agents" / "orchestrator.md")
        self.assertIn("spec-verification", orchestrator)
        self.assertIn("only when the caller opted in", orchestrator)
        autopilot = flat(PLUGIN / "commands" / "autopilot.md")
        self.assertIn("spec-verification", autopilot)
        rules = flat(PLUGIN / "skills" / "autopilot-rules" / "SKILL.md")
        self.assertIn("A brief without a risk tier runs the normal pipeline", rules)

    def test_public_text_is_generic(self):
        paths = [SCRIPT, SKILL, *FIXTURES.glob("*.json"), Path(__file__)]
        for path in paths:
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertIsNone(re.search(r"\bUS-\d+\b", text))
                self.assertIsNone(re.search(r"(?:/Users/|/home/)[a-z]", text))


if __name__ == "__main__":
    unittest.main()
