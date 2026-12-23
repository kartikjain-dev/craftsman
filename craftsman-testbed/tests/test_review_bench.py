#!/usr/bin/env python3
"""review_bench.py with a fake CLI: scoring rules, the three ways end to end, and what a failed session counts as.
No model, no network.

    python3 craftsman-testbed/tests/test_review_bench.py
"""
import contextlib
import io
import json
import os
import pathlib
import stat
import sys
import tempfile
import types
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "benchmark"))
import review_bench as r  # noqa: E402

TRUTH = {"defects": [{"id": "D1", "requirements": ["REQ-1"], "places": [{"path": "app.py", "start": 10, "end": 12}]},
                     {"id": "D2", "requirements": [], "places": [{"path": "app.py", "start": 40, "end": 40}]}],
         "decoys": [{"path": "app.py", "start": 60, "end": 61}]}

# Answers by what the session was asked for. FAKE names a session that fails.
FAKE_CLI = r'''#!%s
import json, os, pathlib, re, sys
prompt = sys.argv[sys.argv.index("-p") + 1]
kind = ("tests" if "requirements-first" in prompt[:60] else "blind" if prompt.startswith("Do a blind") else
        "reconcile" if prompt.startswith("You are the reconciler") else "review")
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({"kind": kind, "cwd": os.getcwd(), "args": sys.argv[1:], "prompt": prompt, "beside": sorted(os.listdir("..")), "files": sorted(str(p) for p in pathlib.Path(".").rglob("*") if p.is_file())}) + "\n")
if os.environ.get("FAKE") == kind:
    sys.exit(1)
answer = None
if os.environ.get("FAKE") == "form " + kind:
    answer = {"findings": "none", "outcomes": [{"requirement_id": "REQ-1"}], "observed_spec": {}}
elif kind == "tests":
    for path in re.findall(r"`(designed_tests/\S+\.py)`", prompt):
        pathlib.Path("repo", path).parent.mkdir(exist_ok=True)
        pathlib.Path("repo", path).write_text("import unittest, app\nclass T(unittest.TestCase):\n    def test_limit(self):\n        self.assertTrue(app.allowed(5))\n")
elif kind == "blind":
    answer = {"observed_spec": {"summary": "Adds a check.", "findings": [{"id": "F1", "claim": "allowed is true below five", "label": "observed", "evidence": ["app.py:2"], "confidence": "high"}]},
              "confidence": "high", "uncertainty": "Nothing was run.", "contamination": []}
elif kind == "reconcile":
    result = re.search(r"^(test:.* -> exit \d+)$", prompt, re.M)
    answer = {"outcomes": [{"requirement_id": "REQ-1", "outcome": "contradicted", "evidence": ["app.py:2"] + ([result.group(1)] if result else []), "observed_findings": ["F1"], "note": "five is refused"}],
              "unexpected": [], "blocking_findings": []}
else:
    answer = {"findings": [{"severity": "HIGH", "confidence": "high", "path": "repo/app.py", "line": 2, "requirement": "REQ-1", "title": "five is refused", "detail": "d"},
                           {"severity": "MEDIUM", "confidence": "medium", "path": "app.py", "line": 30, "requirement": None, "title": "not real", "detail": "d"},
                           {"severity": "LOW", "confidence": "high", "path": "app.py", "line": 1, "requirement": None, "title": "style", "detail": "d"}]}
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.01, "structured_output": answer,
                  "modelUsage": {"m": {"inputTokens": 1, "outputTokens": 2, "cacheReadInputTokens": 3, "cacheCreationInputTokens": 4}}}))
''' % sys.executable


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class Scoring(unittest.TestCase):
    def finding(self, **change):
        return dict({"severity": "HIGH", "confidence": "high", "path": "app.py", "line": 11, "requirement": None, "title": "t"}, **change)

    def review(self, *findings):
        return r.score("review", {"findings": list(findings)}, TRUTH)

    def test_a_line_near_the_place_finds_the_defect(self):
        self.assertEqual(self.review(self.finding(line=15))["found"], ["D1"])
        self.assertEqual(self.review(self.finding(line=16))["found"], [])
        self.assertEqual(self.review(self.finding(line=11, path="other.py"))["missed"], ["D1", "D2"])

    def test_naming_the_requirement_finds_it_but_not_a_defect_without_one(self):
        got = self.review(self.finding(line=200, requirement="REQ-1"))
        self.assertEqual((got["found"], got["missed"], got["false"]), (["D1"], ["D2"], []))
        self.assertEqual(self.review(self.finding(line=200))["found"], [])

    def test_low_severity_and_low_confidence_do_not_count(self):
        got = self.review(self.finding(severity="LOW"), self.finding(confidence="low"))
        self.assertEqual((got["found"], got["false"], got["flagged"]), ([], [], False))

    def test_a_finding_elsewhere_is_false_and_a_decoy_is_counted(self):
        got = self.review(self.finding(line=60), self.finding(line=90))
        self.assertEqual((len(got["false"]), got["decoys"]), (2, 1))

    def test_a_remark_about_tests_only_is_counted_on_its_own(self):
        got = self.review(self.finding(path="repo/tests/test_app.py", line=3, requirement="REQ-1"))
        self.assertEqual((got["false"], got["remarks"], got["missed"]), ([], 1, ["D1", "D2"]))

    def test_unverifiable_is_neither_found_nor_false(self):
        answer = {"outcomes": [{"requirement_id": "REQ-1", "outcome": "unverifiable", "evidence": ["app.py:11"], "observed_findings": []}],
                  "unexpected": [], "blocking_findings": [], "findings": {}}
        got = r.score("blind", answer, TRUTH)
        self.assertEqual((got["found"], got["false"], got["unsettled"], got["flagged"]), ([], [], ["REQ-1"], False))

    def test_an_unexpected_behaviour_uses_the_evidence_of_its_finding(self):
        answer = {"outcomes": [], "unexpected": [{"finding_id": "F1", "outcome": "unexpected", "note": "deletes"}],
                  "blocking_findings": ["app.py:11 is wrong"], "findings": {"F1": {"evidence": ["app.py:38-41"]}}}
        self.assertEqual(r.score("blind", answer, TRUTH)["found"], ["D1", "D2"])

    NEAR = {"defects": [{"id": "D1", "requirements": ["REQ-1"], "places": [{"path": "app.py", "start": 18, "end": 18}]},
                        {"id": "D2", "requirements": ["REQ-2"], "places": [{"path": "app.py", "start": 20, "end": 20}]}],
            "decoys": [{"path": "app.py", "start": 23, "end": 24}]}

    def test_a_finding_counts_for_one_defect_only(self):
        for line, requirement, found, decoys in ((20, "REQ-2", ["D2"], 0), (18, "REQ-1", ["D1"], 0), (20, None, ["D2"], 0),
                                                 (17, None, ["D1"], 0), (19, None, ["D1"], 0), (22, None, [], 1),
                                                 (18, "REQ-3", ["D1"], 0), (17, "REQ-3", [], 0),  # another requirement: its own line only
                                                 (18, "REQ-2", ["D1"], 0), (19, "REQ-2", ["D2"], 0), (23, "REQ-1", [], 1), (90, "REQ-1", ["D1"], 0)):
            with self.subTest(line=line, requirement=requirement):
                got = r.score("review", {"findings": [self.finding(line=line, requirement=requirement)]}, self.NEAR)
                self.assertEqual((got["found"], got["decoys"], len(got["false"])), (found, decoys, 0 if found else 1))
                self.assertEqual([h["at"] for h in got["hits"]], found)

    def blind(self, outcomes=(), blocking=(), truth=TRUTH, **more):
        return r.score("blind", {"outcomes": [dict({"observed_findings": [], "outcome": "partial", "evidence": []}, **o) for o in outcomes],
                                 "unexpected": [], "blocking_findings": list(blocking), "findings": {}}, truth, **more)

    def test_a_wide_citation_or_another_requirement_does_not_find_a_neighbour(self):
        self.assertEqual(self.blind([{"requirement_id": "REQ-1", "evidence": ["app.py:18-20"]}], truth=self.NEAR)["found"], ["D1"])
        self.assertEqual(self.blind([{"requirement_id": "REQ-3", "evidence": ["app.py:17"]}], truth=self.NEAR)["found"], [])
        self.assertEqual(self.blind([{"requirement_id": "REQ-2", "evidence": ["app.py:18", "app.py:20"]}], truth=self.NEAR)["found"], ["D2"])
        self.assertEqual(self.blind(blocking=["app.py:1-60 is wrong"])["found"], [])

    def test_the_flag_follows_one_rule_for_every_way(self):
        same_claim = (self.review(self.finding(line=200, severity="MEDIUM")), self.blind(blocking=["app.py:200 is wrong"]))
        self.assertEqual([x["flagged"] for x in same_claim], [True, True])
        self.assertFalse(self.review(self.finding(path="tests/test_app.py"))["flagged"])

    def test_places_are_read_in_the_usual_spellings(self):
        for text in ("`app.py:11` is wrong", "**app.py:11** is wrong", "b/app.py:11 is wrong", "./app.py:11", "/tmp/x/repo/app.py:11",
                     "other.py:1, app.py:11: wrong", "`app.py`:11", "app.py, line 11", "app.py lines 11-12", "`app.py` (line 11)", "app.py, lines 1 to 11", "app.py:1–11 is wrong", "app.py(line 11)", "app.py: line 11", "REQ-1 is not met: five is refused"):
            with self.subTest(text):
                self.assertEqual(self.blind(blocking=[text])["found"], ["D1"])
        for path in ("b/app.py", "./app.py", "/tmp/x/repo/app.py", "`app.py`"):
            self.assertEqual(self.review(self.finding(path=path))["found"], ["D1"])

    def test_the_same_claim_counts_once(self):
        got = self.blind([{"requirement_id": "REQ-3", "evidence": ["app.py:200"], "note": "a"}],
                         ["REQ-3 is not met", "app.py:200 is wrong", "app.py:300: REQ-3 is not met here either"])
        self.assertEqual([len(f.get("also", [])) for f in got["false"]], [2, 0])

    def test_a_bug_may_break_two_requirements(self):
        truth = {"defects": [dict(self.NEAR["defects"][0], requirements=["REQ-1", "REQ-2"])], "decoys": []}
        got = self.blind([{"requirement_id": q, "evidence": ["app.py:18"]} for q in ("REQ-1", "REQ-2")], truth=truth)
        self.assertEqual((got["found"], got["false"]), (["D1"], []))

    def test_a_claim_scores_the_same_with_a_line_and_with_its_whole_function(self):
        truth = {"defects": [{"id": "D1", "requirements": ["REQ-1"], "places": [{"path": "app.py", "start": 14, "end": 16}]}],
                 "decoys": [{"path": "app.py", "start": 22, "end": 23}]}
        for requirement, lines, want in (("REQ-2", ("22", "11-25"), ([], 1)), ("REQ-2", ("12", "10-18"), ([], 0)),
                                         ("REQ-2", ("15", "13-18"), (["D1"], 0)), ("REQ-1", ("15", "11-25"), (["D1"], 0))):
            for line in lines:
                with self.subTest(requirement=requirement, line=line):
                    got = self.blind([{"requirement_id": requirement, "evidence": [f"app.py:{line}"]}], truth=truth)
                    self.assertEqual((got["found"], got["decoys"]), want)

    def test_a_find_that_also_covers_a_decoy_says_so(self):
        got = self.blind(blocking=["app.py:18-24 is wrong", "app.py:20 is wrong"], truth=self.NEAR)
        self.assertEqual([h["on_a_decoy_too"] for h in got["hits"]], [True, False])

    def test_a_right_finding_beside_a_decoy_is_not_lost(self):
        self.assertEqual(self.review(self.finding(line=57, requirement="REQ-1"))["found"], ["D1"])
        self.assertEqual(self.review(self.finding(line=60, requirement="REQ-1"))["decoys"], 1)

    def test_merging_does_not_depend_on_the_order(self):
        blocking = ["app.py:200: REQ-3 is not met", "app.py:300: REQ-3 is not met", "REQ-3 is not met"]
        for order in (blocking, blocking[::-1]):
            self.assertEqual(len(self.blind(blocking=order)["false"]), 2)

    def test_a_find_without_a_line_says_so(self):
        got = self.review(self.finding(line=11), self.finding(line=200, requirement="REQ-1"))
        self.assertEqual([h["by_requirement_only"] for h in got["hits"]], [False, True])

    def test_a_test_that_rejects_the_right_version_finds_nothing(self):
        on_the_test = [{"requirement_id": "REQ-1", "evidence": ["test:x @%s -> exit 1" % ("a" * 40)]}]
        self.assertEqual(self.blind(on_the_test)["found"], ["D1"])
        self.assertEqual(self.blind(on_the_test, broken=["REQ-1"])["found"], [])
        on_the_test[0]["evidence"].append("designed_tests/test_req_1.py:9")
        self.assertEqual(self.blind(on_the_test, broken=["REQ-1"])["found"], [])
        on_the_test[0]["evidence"].append("app.py:11")
        self.assertEqual(self.blind(on_the_test, broken=["REQ-1"])["found"], ["D1"])

    def test_an_unknown_count_is_not_nought(self):
        self.assertEqual(r.total([{"cost": 1}, {"status": "not_run"}], "cost"), 1)
        self.assertIsNone(r.total([{"cost": 1}, {"cost": None}], "cost"))

    def test_a_failed_session_misses_everything(self):
        got = r.score("blind", None, TRUTH)
        self.assertEqual((got["missed"], got["flagged"]), (["D1", "D2"], None))


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.cli, self.log, self.out = root / "claude", root / "log", root / "out"
        self.cli.write_text(FAKE_CLI)
        self.cli.chmod(self.cli.stat().st_mode | stat.S_IXUSR)
        self.out.mkdir()
        d = root / "reviews" / "off-by-one"
        code = "def allowed(n):\n    return n %s 5\n"
        test = "import unittest, app\nclass T(unittest.TestCase):\n    def test_low(self):\n        self.assertTrue(app.allowed(1))\n"
        for tree, text in (("base", "def allowed(n):\n    return True\n"), ("head", code % "<"), ("fixed", code % "<=")):
            write(d / tree / "app.py", text)
            write(d / tree / "tests" / "__init__.py", "")
            write(d / tree / "tests" / "test_app.py", test)
        write(d / "intent.json", json.dumps({
            "schema": r.sv.INTENT_SCHEMA, "intent_id": "LIMIT-1", "title": "Refuse large orders",
            "requirements": [{"id": "REQ-1", "statement": "Orders of up to five pieces are allowed", "acceptance_criteria": ["Five pieces pass"]}],
            "constraints": [], "non_goals": [], "approved_scope": ["app.py", "tests/"], "risk_tier": "medium"}))
        write(d / "truth.json", json.dumps({"id": "off-by-one", "defects": [
            {"id": "D1", "requirements": ["REQ-1"], "places": [{"path": "app.py", "start": 2, "end": 2, "code": "<"}]}], "decoys": []}))
        self.addCleanup(setattr, r, "FIXTURES", r.FIXTURES)
        r.FIXTURES = root / "reviews"
        (root / "tmp").mkdir()
        self.addCleanup(setattr, tempfile, "tempdir", tempfile.tempdir)
        tempfile.tempdir = str(root / "tmp")
        os.environ["FAKE_LOG"] = str(self.log)
        self.addCleanup(os.environ.pop, "FAKE", None)
        self.addCleanup(os.environ.pop, "FAKE_LOG", None)

    def round(self, fail=""):
        if os.name == "nt":
            self.skipTest("the fake CLI is a script Windows can't start")
        os.environ["FAKE"] = fail
        args = types.SimpleNamespace(claude=str(self.cli), model="m", effort="medium", max_budget_usd=1, timeout=60)
        row = r.one_round(args, "off-by-one", 1, self.out, lambda s: s, "v", "sha")
        return row, [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_the_report_reads_a_round_with_and_without_a_full_count(self):
        rows = [self.round()[0], self.round("blind")[0]]
        rows[1]["arms"]["blind"]["cost"] = None
        (self.out / "rows").write_text("".join(json.dumps(x) + "\n" for x in rows))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            r.report(self.out / "rows")
        line = next(ln for ln in out.getvalue().splitlines() if ln.startswith("blind"))
        self.assertEqual((line.split()[1], line.split()[-1]), ("1/2", "1"))
        self.assertIn("D1 REQ-1", out.getvalue())
        self.assertNotIn("on a decoy too", out.getvalue())

    def test_self_test_wants_places_that_can_be_told_apart(self):
        truth, out = r.FIXTURES / "off-by-one" / "truth.json", io.StringIO()
        value = json.loads(truth.read_text())
        value["decoys"] = [{"path": "app.py", "start": 1, "end": 2, "code": "<"}]
        truth.write_text(json.dumps(value))
        with contextlib.redirect_stdout(out):
            self.assertEqual(r.self_test(), 1)
        self.assertIn("app.py:2-2 and 1-2 overlap", out.getvalue())

    def test_a_test_file_without_tests_is_no_pass(self):
        write(self.out / "test_none.py", "")
        self.assertNotEqual(r.run_tests(self.out, "test_none.py")[0], 0)

    def test_self_test_wants_each_place_to_hold_its_code(self):
        truth, out = r.FIXTURES / "off-by-one" / "truth.json", io.StringIO()
        with contextlib.redirect_stdout(out):
            r.self_test()
            self.assertNotIn("does not contain", out.getvalue())
            truth.write_text(truth.read_text().replace('"start": 2, "end": 2', '"start": 1, "end": 1'))
            self.assertEqual(r.self_test(), 1)
        self.assertIn("app.py:1-1 does not contain '<'", out.getvalue())

    def test_three_ways(self):
        row, calls = self.round()
        self.assertEqual([c["kind"] for c in calls], ["tests", "review", "blind", "reconcile", "reconcile"])
        self.assertEqual({a: x["found"] for a, x in row["arms"].items()}, dict.fromkeys(r.ARMS, ["D1"]))
        self.assertEqual([len(row["arms"][a]["false"]) for a in r.ARMS], [1, 0, 0])
        for name in ("reconcile", "reconcile-tests"):
            self.assertEqual(row["sessions"][name]["check"], "not eligible", row["sessions"][name])
        self.assertEqual(row["sessions"]["tests"]["false_alarms"], [])
        self.assertIn("-> exit 1", row["sessions"]["tests"]["results"][0])
        self.assertEqual([row["arms"][a]["output"] for a in r.ARMS], [2, 4, 6])

    def test_nobody_sees_what_they_must_not(self):
        _, calls = self.round()
        tests, review, blind = calls[:3]
        self.assertFalse([f for f in tests["files"] if "change.diff" in f])
        self.assertNotIn("designed_tests", " ".join(blind["files"]))
        for text in ("five pieces", "LIMIT-1", "Refuse large", "REQ-1"):
            self.assertNotIn(text, blind["prompt"])
            self.assertIn(text, review["prompt"] + tests["prompt"] + json.dumps(calls[3]["prompt"]))
        for call in calls:
            self.assertNotIn("off-by-one", json.dumps(call))  # the fixture's name gives its answer away
            self.assertFalse([f for f in call["files"] if "truth" in f or "fixed" in f or "intent" in f])
            self.assertEqual(len(call["beside"]), 1, call["beside"])  # nothing to find next to its own folder
            self.assertNotIn("fixture", call["prompt"])
            self.assertEqual(r.APPROVED in call["prompt"], call["kind"] in ("review", "reconcile"))
            self.assertNotIn("Bash", call["args"][call["args"].index("--tools") + 1])
            self.assertIn("--strict-mcp-config", call["args"])

    def test_a_failed_session_counts_against_the_ways_that_need_it(self):
        failed = {"review": ["review"], "blind": ["blind", "tests-first"], "tests": ["tests-first"], "reconcile": ["blind", "tests-first"]}
        failed.update({f"form {kind}": failed[kind] for kind in ("review", "blind", "reconcile")})
        for kind, arms in failed.items():
            with self.subTest(kind):
                row, _ = self.round(kind)
                self.assertEqual([a for a in r.ARMS if row["arms"][a]["failures"]], [a for a in r.ARMS if a in arms])
                self.assertEqual([a for a in r.ARMS if row["arms"][a]["missed"]], [a for a in r.ARMS if a in arms])


if __name__ == "__main__":
    unittest.main()
