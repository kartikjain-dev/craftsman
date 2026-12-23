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
                     "subagents_used": [], "model_ids": [model], "reviews": 1, "repairs": 0,
                     "harness_sha": "c" * 40, "os": "test 1", "checks_failed_after": [], "visible_tests_exit_before": 0,
                     "visible_tests_exit_after": 0, "loaded_plugins": ["craftsman"],
                     "mcp_servers": [], "cache_creation_tokens": 2000, "cache_read_tokens": 3000,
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
    return {"model_ids": [NEW], "model_evidence": dict({"parent": call(NEW), "specialists": [], "overrides": [], "fallback": False}, **over)}


class Labels(unittest.TestCase):
    def label(self, **details):
        return cm.evidence_label(receipt(model=NEW, details=details))[0]

    def test_parent_only(self):
        self.assertEqual(self.label(), "parent-only")

    def test_mixed_names_the_specialist(self):
        spec = [call("claude-sonnet-5-6", agent="reviewer")]
        ev = dict(evidence(specialists=spec), model_ids=[NEW, "claude-sonnet-5-6"], subagents_used=["reviewer"])
        self.assertEqual(self.label(**ev), "mixed")

    def test_overridden(self):
        for ev in (evidence(overrides=["CLAUDE_CODE_SUBAGENT_MODEL"]), evidence(fallback=True),
                   dict(evidence(parent=call(NEW, observed=OLD)), model_ids=[OLD])):
            self.assertEqual(self.label(**ev), "overridden", ev)
        r = receipt(model="opus", details=dict(evidence(parent=call("opus", observed="claude-sonnet-5-6")),
                                               model_ids=["claude-sonnet-5-6"]))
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

    def test_an_agent_or_model_nobody_accounts_for_is_unknown(self):
        for over in ({"subagents_used": None}, {"model_ids": None}, {"model_ids": [NEW, "claude-haiku-5-5"]},
                     {"model_ids": []}, {"model_ids": ["claude-sonnet-5-6"]}):
            self.assertEqual(self.label(**dict(evidence(), **over)), "unknown", over)

    def test_a_dated_release_of_the_requested_model_is_not_an_override(self):
        for asked, seen, label in ((NEW, NEW + "-20261201", "parent-only"), (NEW, NEW + "-fast", "overridden"),
                                   (NEW + "-20261001", NEW + "-20261201", "overridden"), (NEW + "-20261001", NEW, "overridden")):
            ev = dict(evidence(parent=call(asked, observed=seen)), model_ids=[seen])
            self.assertEqual(cm.evidence_label(receipt(model=asked, details=ev))[0], label, (asked, seen))

    def test_aggregate_model_usage_alone_is_unknown(self):
        self.assertEqual(self.label(model_evidence=None, model_ids=[NEW, "claude-sonnet-5-6"]), "unknown")

    def test_the_record_and_its_evidence_must_name_the_same_model(self):
        self.assertEqual(cm.evidence_label(receipt(model=OLD, details=evidence()))[0], "unknown")


class Verdicts(unittest.TestCase):
    def compare(self, records, vary="model", runs=5):
        return cm.compare(records, "control", "candidate", vary, runs)

    def assertNotCounted(self, records, reason, **kw):
        rows = self.compare(records, **kw)
        self.assertEqual([r["task"] for r in rows], sorted({r["task_id"] for r in records}))
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row["verdict"], "NOT COUNTED", row)
            self.assertIn(reason, " ".join(row["reasons"]))

    def test_clean_matched_runs_count_for_every_scenario(self):
        rows = self.compare([r for t in SCENARIOS for r in arms(t)])
        self.assertEqual([r["task"] for r in rows], sorted(SCENARIOS))
        for row in rows:
            self.assertEqual((row["verdict"], row["reasons"]), ("LOWER", []), row)

    def test_equal_or_more_tokens_is_not_lower(self):
        for tokens in (1000, 1200):
            self.assertEqual(self.compare(arms(candidate={"tokens": tokens}))[0]["verdict"], "NOT LOWER")

    def test_failed_gates(self):
        for bad in ({"tests_pass": False}, {"regressions": 1}, {"unrelated_files": ["x"]}, {"exit_status": "timeout"},
                    {"tests_pass": None}, {"regressions": None}):
            for run in (0, -1):  # a control run, a candidate run
                recs = arms()
                recs[run].update(bad)
                self.assertNotCounted(recs, "failed gate")

    def test_broken_visible_tests_fail_the_run(self):
        for value in (1, None):
            recs = arms()
            recs[-1]["details"]["visible_tests_exit_after"] = value
            self.assertNotCounted(recs, "visible tests")

    def test_a_pass_that_lists_a_failed_check_is_a_failure(self):
        for value in (["bug_approval"], None):
            recs = arms()
            recs[-1]["details"]["checks_failed_after"] = value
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
        for key, value in (("cache_state", "warm"), ("cache_state", None), ("prompt_sha256", "b2"), ("tools", None), ("budget_usd", 9),
                           ("harness_sha", "d" * 40), ("os", "test 2")):
            recs = arms()
            recs[0]["details"][key] = value
            self.assertNotCounted(recs, key)

    def test_plugin_absence_must_be_recorded(self):
        recs = arms()
        for r in recs:
            r["plugin_version"], r["details"]["loaded_plugins"] = None, []
        self.assertEqual(self.compare(recs)[0]["verdict"], "LOWER")
        for r in recs:
            del r["plugin_version"]
        self.assertNotCounted(recs, "plugin_version is not recorded")

    def test_the_plugins_that_loaded_must_match_the_arm_and_the_record(self):
        for value in ([], None):
            recs = arms()
            for r in recs[5:]:
                r["details"]["loaded_plugins"] = value
            self.assertNotCounted(recs, "loaded_plugins")
        recs = arms()
        for r in recs:
            r["details"]["loaded_plugins"] = []
        self.assertNotCounted(recs, "loaded plugins don't fit plugin_version")
        recs = arms()
        for r in recs[5:]:
            r["details"]["mcp_servers"] = ["extra"]
        self.assertNotCounted(recs, "mcp_servers differs")

    def test_an_unlisted_setting_that_differs_is_not_a_match(self):
        recs = arms()
        for r in recs[5:]:
            r["details"]["new_setting"] = 1
        self.assertNotCounted(recs, "new_setting differs")
        recs = arms()
        for r in recs[5:]:
            r["machine"] = "other"
        self.assertNotCounted(recs, "machine differs")
        recs = arms()  # the same name on the other level is another field
        for r in recs[5:]:
            r["tools"], r["details"]["model"] = "t2", OLD
        self.assertNotCounted(recs, "tools differs")
        self.assertNotCounted(recs, "details.model differs")

    def test_inventories_missing_from_every_run_are_not_a_match(self):
        for key in ("loaded_plugins", "mcp_servers"):
            recs = arms()
            for r in recs:
                del r["details"][key]
            self.assertNotCounted(recs, f"{key} is not recorded")

    def test_the_same_specialist_on_another_model_is_not_matched(self):
        recs = arms()
        for r, model in zip(recs, ["claude-sonnet-5-6"] * 5 + ["claude-haiku-5-5"] * 5):
            r["details"].update(subagents_used=["reviewer"], model_ids=[r["model"], model])
            r["details"]["model_evidence"]["specialists"] = [call(model, agent="reviewer")]
        self.assertNotCounted(recs, "specialists")

    def test_an_empty_or_dirty_version_is_not_recorded(self):
        recs = arms()
        for r in recs:
            r["cli_version"] = ""
        self.assertNotCounted(recs, "cli_version is not recorded")
        recs = arms()
        for r in recs:
            r["details"]["harness_sha"] += "+dirty"
        self.assertNotCounted(recs, "harness_sha is not a clean commit")

    def test_the_record_and_its_evidence_must_name_the_same_effort(self):
        recs = arms(control={"model": NEW}, candidate={"effort": "high"})
        for r in recs[5:]:
            r["details"]["model_evidence"]["parent"].update(effort_requested="low", effort_observed="low")
        self.assertNotCounted(recs, "effort was not observed", vary="effort")
        self.assertNotCounted(arms(control={"effort": "cli-default"}, candidate={"effort": "cli-default"}), "effort was not observed")

    def test_observed_models_and_effort_are_what_is_compared(self):
        def opus(observed, **kw):
            return dict({"model": "opus", "details": dict(evidence(parent=call("opus", observed=observed)), model_ids=[observed])}, **kw)
        self.assertNotCounted(arms(control=opus(OLD), candidate=opus(NEW, brief="b2")), "observed parent model", vary="brief")
        self.assertNotCounted(arms(control=opus(NEW)), "observed parent model does not differ")
        recs = arms()
        recs[-1]["details"]["model_evidence"]["parent"]["effort_observed"] = "high"
        self.assertNotCounted(recs, "effort was not observed")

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
            r["details"].update(subagents_used=["reviewer"], model_ids=[NEW, "claude-sonnet-5-6"])
            r["details"]["model_evidence"]["specialists"] = [call("claude-sonnet-5-6", agent="reviewer")]
        self.assertNotCounted(recs, "specialists")
        for r in recs[:5]:
            r["details"].update(subagents_used=["reviewer"], model_ids=[OLD, "claude-sonnet-5-6"])
            r["details"]["model_evidence"]["specialists"] = [call("claude-sonnet-5-6", agent="reviewer")]
        self.assertEqual(self.compare(recs)[0]["verdict"], "LOWER")
        recs[-1]["details"]["model_evidence"]["specialists"][0]["effort_observed"] = "high"
        self.assertNotCounted(recs, "effort was not observed")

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
        for value in (None, -100, 1.5, 10 ** 400):
            recs[-1]["input_tokens"] = value
            self.assertNotCounted(recs, "tokens")
        for key, value in (("cache_read_tokens", None), ("cache_creation_tokens", 1999)):
            recs = arms()
            recs[-1]["details"][key] = value
            self.assertNotCounted(recs, "tokens")
        recs = arms()
        recs[-1]["output_tokens"] = 0
        self.assertNotCounted(recs, "tokens")
        recs = arms()  # one cache count missing, but a total all the same
        recs[-1]["cache_tokens"], recs[-1]["details"]["cache_read_tokens"] = 2000, None
        self.assertNotCounted(recs, "tokens")

    def test_failed_control_runs_stay_in_its_total(self):
        recs = arms()
        recs[0]["tests_pass"] = False
        self.assertNotCounted(recs, "failed gate")
        row = self.compare(recs)[0]
        self.assertEqual(row["control"]["accepted"], 4)
        self.assertEqual(row["control"]["tokens_per_accepted"], 5 * 6100 / 4)
        self.assertEqual(row["control"]["fresh"], 5000)
        self.assertEqual(row["control"]["cached"], 25000)

    def test_a_retried_run_keeps_the_failed_attempt(self):
        recs = arms()
        recs[-1]["tests_pass"] = False
        recs.append(receipt(arm="candidate", model=NEW, n=5, tokens=800))  # the rerun
        self.assertNotCounted(recs, "failed gate")
        row = self.compare(recs)[0]["candidate"]
        self.assertEqual((row["runs"], row["accepted"]), (6, 5))
        # The failed attempt's tokens, seconds and cost are still paid for.
        self.assertEqual((row["tokens_per_accepted"], row["seconds"], row["cost"]), (6 * 5900 / 5, 360.0, 3.0))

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

    def test_malformed_records_are_an_error_that_names_the_line(self):
        for key, value in (("details", [1]), ("details", None), ("run_id", []), ("run_id", None), ("task_id", None), ("arm", 3)):
            code, out = self.run_cli(json.dumps(receipt()) + "\n" + json.dumps(dict(receipt(), **{key: value})) + "\n", "--vary", "model")
            self.assertEqual(code, 2, out)
            self.assertIn(f"record 2: {key}", out)
            self.assertNotIn("Traceback", out)
        for key, value in (("model_evidence", "bad"), ("subagents_used", 1), ("model_ids", 1), ("checks_failed_after", 1),
                           ("loaded_plugins", 1), ("mcp_servers", "x")):
            code, out = self.run_cli(json.dumps(receipt(details={key: value})) + "\n", "--vary", "model")
            self.assertEqual(code, 2, out)
            self.assertIn(f"record 1: details.{key}", out)

    def test_bad_input_is_an_error(self):
        for text in ("{not json\n", "[]\n", ""):
            code, out = self.run_cli(text, "--vary", "model")
            self.assertEqual(code, 2, out)
        self.assertEqual(self.run_cli(json.dumps(receipt()) + "\n", "--vary", "model", "--runs", "0")[0], 2)
        self.assertEqual(self.run_cli(json.dumps(receipt(arm="other")) + "\n", "--vary", "model")[0], 2)


if __name__ == "__main__":
    unittest.main()
