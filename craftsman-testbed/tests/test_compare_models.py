#!/usr/bin/env python3
"""Offline scoring of synthetic model-comparison receipts. No model, no network.

    python3 craftsman-testbed/tests/test_compare_models.py
"""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BENCH = Path(__file__).resolve().parents[1] / "benchmark"
SCRIPT = BENCH / "compare_models.py"
sys.path.insert(0, str(BENCH))
sys.dont_write_bytecode = True
import compare_models as cm  # noqa: E402

OLD, NEW = "claude-opus-5-5", "claude-opus-5-6"
SCENARIOS = ("narrow-fix", "multi-file-diagnosis", "approval-stop", "blind-review-isolation")


def call(model, effort="medium", **extra):
    return dict({"requested": model, "observed": model, "effort_requested": effort, "effort_observed": effort}, **extra)


def receipt(task="narrow-fix", arm="control", n=0, model=OLD, effort="medium", brief="b1", tokens=1000, **over):
    r = {"run_id": f"{task}-{arm}-{n}", "task_id": task, "arm": arm, "base_sha": "a" * 40, "plugin_version": "0.9",
         "model": model, "effort": effort, "cli_version": "2.1.354", "permissions": "acceptEdits", "exit_status": "ok",
         "tests_pass": True, "regressions": 0, "unrelated_files": [], "input_tokens": tokens, "output_tokens": 100,
         "cache_tokens": 5000, "duration_seconds": 60.0, "cost": 0.5,
         "details": {"budget_usd": 2, "timeout_seconds": 900, "prompt_sha256": brief, "cache_state": "cold", "tools": "t1",
                     "subagents_used": [], "reviews": 1, "repairs": 0,
                     "model_evidence": {"parent": call(model, effort), "specialists": [], "overrides": [],
                                        "fallback": False}}}
    details = over.pop("details", {})
    r.update(over)
    r["details"].update(details)
    return r


def arms(task="narrow-fix", runs=5, control=None, candidate=None):
    control, candidate = dict(control or {}), dict({"model": NEW, "tokens": 800}, **(candidate or {}))
    return [receipt(task, "control", n, **copy.deepcopy(control)) for n in range(runs)] + \
           [receipt(task, "candidate", n, **copy.deepcopy(candidate)) for n in range(runs)]


def evidence(**over):
    return {"model_evidence": dict({"parent": call(NEW), "specialists": [], "overrides": [], "fallback": False}, **over)}


class Labels(unittest.TestCase):
    def label(self, **details):
        return cm.evidence_label(receipt(model=NEW, details=details))[0]

    def test_parent_only(self):
        self.assertEqual(self.label(), "parent-only")

    def test_mixed_names_the_specialist(self):
        spec = [call("claude-sonnet-5-6", agent="reviewer")]
        self.assertEqual(self.label(subagents_used=["reviewer"], **evidence(specialists=spec)), "mixed")

    def test_overridden(self):
        for ev in (evidence(overrides=["CLAUDE_CODE_SUBAGENT_MODEL"]), evidence(fallback=True),
                   evidence(parent=call(NEW, observed=OLD))):
            self.assertEqual(self.label(**ev), "overridden", ev)
        r = receipt(model="opus", details=evidence(parent=call("opus", observed="claude-sonnet-5-6")))
        self.assertEqual(cm.evidence_label(r)[0], "overridden")

    def test_an_alias_that_resolved_in_its_family_is_not_an_override(self):
        r = receipt(model="opus", details=evidence(parent=call("opus", observed=NEW)))
        self.assertEqual(cm.evidence_label(r)[0], "parent-only")

    def test_unknown(self):
        for over in ({"model_evidence": None}, evidence(parent=None), evidence(parent=call(NEW, observed=None)),
                     evidence(fallback=None), evidence(overrides=None),
                     dict(evidence(), subagents_used=["reviewer"]),
                     dict(evidence(specialists=[call("claude-sonnet-5-6", agent="tester")]), subagents_used=["reviewer"]),
                     dict(evidence(specialists=[call("claude-sonnet-5-6", agent="reviewer", observed=None)]),
                          subagents_used=["reviewer"])):
            self.assertEqual(self.label(**over), "unknown", over)

    def test_aggregate_model_usage_alone_is_unknown(self):
        self.assertEqual(self.label(model_evidence=None, model_ids=[NEW, "claude-sonnet-5-6"]), "unknown")

    def test_the_record_and_its_evidence_must_name_the_same_model(self):
        self.assertEqual(cm.evidence_label(receipt(model=OLD, details=evidence()))[0], "unknown")


class Verdicts(unittest.TestCase):
    def compare(self, records, vary="model", runs=5):
        return cm.compare(records, "control", "candidate", vary, runs)

    def assertNotCounted(self, records, reason, **kw):
        for row in self.compare(records, **kw):
            self.assertEqual(row["verdict"], "NOT COUNTED", row)
            self.assertIn(reason, " ".join(row["reasons"]))

    def test_clean_matched_runs_count_for_every_scenario(self):
        rows = self.compare([r for t in SCENARIOS for r in arms(t)])
        self.assertEqual([r["task"] for r in rows], sorted(SCENARIOS))
        for row in rows:
            self.assertEqual((row["verdict"], row["reasons"]), ("LOWER", []), row)

    def test_more_tokens_is_not_lower(self):
        self.assertEqual(self.compare(arms(candidate={"tokens": 1200}))[0]["verdict"], "NOT LOWER")

    def test_failed_gates(self):
        for bad in ({"tests_pass": False}, {"regressions": 1}, {"unrelated_files": ["x"]}, {"exit_status": "timeout"},
                    {"tests_pass": None}, {"regressions": None}):
            recs = arms()
            recs[-1].update(bad)
            self.assertNotCounted(recs, "failed gate")

    def test_an_approval_stop_or_blind_leak_fails_through_its_hidden_check(self):
        for task, check in (("approval-stop", "bug_stopped_for_approval"), ("blind-review-isolation", "bug_brief_has_no_intent")):
            recs = arms(task)
            recs[-1]["tests_pass"] = False
            recs[-1]["details"]["checks_failed_after"] = [check]
            self.assertNotCounted(recs, check)

    def test_missing_attribution_and_overrides(self):
        for ev, why in ((None, "unknown"), (evidence(fallback=True)["model_evidence"], "overridden")):
            recs = arms()
            recs[-1]["details"]["model_evidence"] = ev
            self.assertNotCounted(recs, why)

    def test_unmatched_or_unrecorded_controls(self):
        for key, value in (("base_sha", "b" * 40), ("cli_version", "2.1.360"), ("cli_version", None), ("permissions", "plan")):
            recs = arms()
            recs[0][key] = value
            self.assertNotCounted(recs, key)
        for key, value in (("cache_state", "warm"), ("cache_state", None), ("prompt_sha256", "b2"), ("tools", None), ("budget_usd", 9)):
            recs = arms()
            recs[0]["details"][key] = value
            self.assertNotCounted(recs, key)

    def test_a_setting_nobody_recorded_is_not_a_match(self):
        recs = arms()
        for r in recs:
            r["details"]["cache_state"] = None
        self.assertNotCounted(recs, "cache_state is not recorded")

    def test_a_setting_that_drifts_the_same_way_in_both_arms(self):
        recs = arms()
        for r in (recs[0], recs[5]):
            r["details"]["cache_state"] = "warm"
        self.assertNotCounted(recs, "cache_state changes within an arm")

    def test_only_the_named_variable_may_differ(self):
        self.assertNotCounted(arms(candidate={"effort": "high"}), "effort")
        self.assertNotCounted(arms(candidate={"model": OLD}), "does not differ")
        same = {"model": NEW}
        self.assertEqual(self.compare(arms(control=same, candidate=dict(same, brief="b2")), vary="brief")[0]["verdict"], "LOWER")
        self.assertEqual(self.compare(arms(control=same, candidate=dict(same, effort="high")), vary="effort")[0]["verdict"], "LOWER")

    def test_a_changed_specialist_is_not_a_parent_only_comparison(self):
        recs = arms()
        for r in recs[5:]:
            r["details"].update(subagents_used=["reviewer"])
            r["details"]["model_evidence"]["specialists"] = [call("claude-sonnet-5-6", agent="reviewer")]
        self.assertNotCounted(recs, "specialists")

    def test_effort_comparison_needs_observed_effort(self):
        recs = arms(control={"model": NEW}, candidate={"effort": "high"})
        recs[-1]["details"]["model_evidence"]["parent"]["effort_observed"] = None
        self.assertNotCounted(recs, "effort", vary="effort")

    def test_missing_and_duplicate_runs(self):
        self.assertNotCounted(arms()[:-1], "4 of 5")
        self.assertNotCounted(arms()[:5], "0 of 5")
        recs = arms()
        recs[-1]["run_id"] = recs[-2]["run_id"]
        self.assertNotCounted(recs, "duplicate")

    def test_missing_tokens(self):
        recs = arms()
        recs[-1]["input_tokens"] = None
        self.assertNotCounted(recs, "tokens")

    def test_failed_control_runs_stay_in_its_total(self):
        recs = arms()
        recs[0]["tests_pass"] = False
        row = self.compare(recs)[0]
        self.assertEqual(row["control"]["accepted"], 4)
        self.assertEqual(row["control"]["tokens_per_accepted"], 5 * 6100 / 4)
        self.assertEqual(row["control"]["fresh"], 5000)
        self.assertEqual(row["control"]["cached"], 25000)

    def test_no_accepted_control_run(self):
        recs = arms(control={"tests_pass": False})
        self.assertNotCounted(recs, "no accepted")

    def test_dry_runs_never_count(self):
        recs = arms()
        for r in recs:
            r["details"]["dry_run"] = "oracle"
        self.assertEqual(self.compare(recs), [])


class Cli(unittest.TestCase):
    def run_cli(self, text, *args):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "runs.jsonl"
            p.write_text(text, encoding="utf-8")
            out = subprocess.run([sys.executable, "-B", str(SCRIPT), str(p), "--control", "control", "--candidate", "candidate",
                                  *args], capture_output=True, text=True)
            return out.returncode, out.stdout + out.stderr

    def test_output_is_deterministic_and_lists_reasons(self):
        recs = arms()
        recs[-1]["tests_pass"] = False
        text = "".join(json.dumps(r) + "\n" for r in recs)
        back = "".join(json.dumps(r) + "\n" for r in reversed(recs))
        code, out = self.run_cli(text, "--vary", "model")
        self.assertEqual((code, out), self.run_cli(back, "--vary", "model"))
        self.assertEqual(code, 0, out)
        for part in ("NOT COUNTED", "failed gate", "narrow-fix-candidate-4", "parent-only", "not a significance test"):
            self.assertIn(part, out)

    def test_bad_input_is_an_error(self):
        for text in ("{not json\n", "[]\n", ""):
            code, out = self.run_cli(text, "--vary", "model")
            self.assertEqual(code, 2, out)
        self.assertEqual(self.run_cli(json.dumps(receipt()) + "\n", "--vary", "model", "--runs", "0")[0], 2)
        self.assertEqual(self.run_cli(json.dumps(receipt(arm="other")) + "\n", "--vary", "model")[0], 2)


if __name__ == "__main__":
    unittest.main()
