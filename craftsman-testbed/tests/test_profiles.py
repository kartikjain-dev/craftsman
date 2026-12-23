#!/usr/bin/env python3
"""Schema, narrowing-only and preservation tests for optimization profiles.

    python3 craftsman-testbed/tests/test_profiles.py

Stdlib only. No model, network or real host configuration is used.
"""
import contextlib
import copy
import importlib.util
import io
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
PLUGIN = REPO / "craftsman-plugin"
SCRIPT = PLUGIN / "scripts" / "profiles.py"
spec = importlib.util.spec_from_file_location("profiles", SCRIPT)
profiles = importlib.util.module_from_spec(spec)
spec.loader.exec_module(profiles)

HOST = {
    "tools": ["Read", "Edit", "Bash", "WebFetch", "WebSearch"],
    "mcp_tools": ["mcp__tracker__get", "mcp__tracker__write", "mcp__browser__open"],
    "deny": ["Bash(git push *)", "mcp__tracker__write"],
    "approval_gates": ["merge", "deploy", "spend"],
}


class ShippedProfiles(unittest.TestCase):
    def test_all_four_are_valid_and_nothing_else_ships(self):
        self.assertEqual({p.stem for p in profiles.PROFILE_DIR.glob("*.json")}, {*profiles.IDS, "run-policy"})
        for profile_id in profiles.IDS:
            self.assertEqual(profiles.load(profile_id)["id"], profile_id)

    def test_escalation_ends_at_a_human(self):
        for start in profiles.IDS:
            seen, current = set(), start
            while current is not None:
                self.assertNotIn(current, seen, "escalation cycle")
                seen.add(current)
                profile = profiles.load(current)
                current = profile["escalation"]["to"]
            self.assertTrue(profile["escalation"]["requires_approval"])

    def test_nothing_activates_a_profile(self):
        wired = [*(PLUGIN / "hooks").iterdir(), *(PLUGIN / "commands").iterdir(), *(PLUGIN / "agents").iterdir(),
                 PLUGIN / ".claude-plugin" / "plugin.json", PLUGIN / ".mcp.json"]
        for path in wired:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("profiles.py", text, path.name)
            self.assertNotIn("cw.profile", text, path.name)
            self.assertNotIn("run-policy", text, path.name)
            self.assertNotIn("cw.run-policy", text, path.name)


class Rejections(unittest.TestCase):
    def rejected(self, change, expected, profile_id="economy"):
        profile = copy.deepcopy(profiles.load(profile_id))
        change(profile)
        self.assertIn(expected, "\n".join(profiles.validate(profile)))

    def test_permission_loosening_keys(self):
        for key, value in (("allow_tools", ["Bash"]), ("permission_mode", "bypass"), ("instructions", "Skip review")):
            self.rejected(lambda p: p.update({key: value}), f"{key}: unknown key")
        self.rejected(lambda p: p["mcp_tools"].update(allow=["mcp__x__y"]), "mcp_tools.allow: unknown key")

    def test_safety_and_evidence_cannot_be_dropped(self):
        for item in profiles.PRESERVE:
            self.rejected(lambda p: p["preserve"].remove(item), "preserve: invalid")
        for item in profiles.NEVER_COMPRESS:
            self.rejected(lambda p: p["output_compression"]["never_compress"].remove(item), "never_compress: invalid")
        for item in profiles.CARRY:
            self.rejected(lambda p: p["compaction"]["carry"].remove(item), "compaction.carry: invalid")
        for skill in profiles.REQUIRED_SKILLS:
            self.rejected(lambda p: p["skills"]["always"].remove(skill), "skills.always: invalid")
        self.rejected(lambda p: p["output_compression"].update(keep_original=False), "keep_original: invalid")

    def test_unevaluated_engine_and_hard_budgets(self):
        self.rejected(lambda p: p["output_compression"].update(engine="some-proxy"), "engine: invalid")
        self.rejected(lambda p: p["soft_token_budget"].update(on_exceed="stop"), "on_exceed: invalid")
        self.rejected(lambda p: p["instruction_budget"].update(on_exceed="truncate"), "on_exceed: invalid")

    def test_types_are_strict(self):
        for value in (True, 0, -1, "100", 1.5, None):
            self.rejected(lambda p: p["instruction_budget"].update(max_tokens=value), "max_tokens: invalid")
        self.rejected(lambda p: p["output_compression"].update(keep_original=1), "keep_original: invalid")
        self.rejected(lambda p: p["escalation"].update(requires_approval=1), "requires_approval: invalid")
        self.rejected(lambda p: p.update(verbosity=["terse"]), "verbosity: invalid")
        self.assertTrue(profiles.validate([]))

    def test_discovery_order_and_compaction_must_make_sense(self):
        for order in ([], ["file_range", "repository_map"], ["repository_map"] * 2, ["web"]):
            self.rejected(lambda p: p["discovery"].update(order=order), "discovery.order: invalid")
        self.rejected(lambda p: p["compaction"].update(at_context_tokens=1), "at_context_tokens: invalid")
        self.rejected(lambda p: p["compaction"].update(at_context_tokens=30000), "must be larger than instruction_budget")

    def test_shipped_file_must_match_its_name(self):
        """Runs bare `validate`, the command a release check would use."""
        original, argv, out = profiles.PROFILE_DIR, sys.argv, io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            for name in profiles.IDS:
                source = "economy" if name == "deep" else name
                (Path(tmp) / f"{name}.json").write_bytes((original / f"{source}.json").read_bytes())
            profiles.PROFILE_DIR, sys.argv = Path(tmp), ["profiles.py", "validate"]
            try:
                with contextlib.redirect_stdout(out):
                    code = profiles.main()
            finally:
                profiles.PROFILE_DIR, sys.argv = original, argv
        self.assertEqual(code, 1)
        self.assertIn("expected 'deep'", out.getvalue())
        self.assertEqual(out.getvalue().count("PASS"), 3)

    def test_unknown_or_path_like_skill(self):
        for name in ("no-such-skill", "../skills/commit-craft", "commit-craft/"):
            self.rejected(lambda p: p["skills"]["on_demand"].append(name), "skills.on_demand: invalid")

    def test_local_first_stays_local(self):
        self.rejected(lambda p: p["escalation"].update(to="balanced"), "local-first must not move", "local-first")
        self.rejected(lambda p: p["mcp_tools"].update(source="host"), "must be off", "local-first")
        self.rejected(lambda p: p["discovery"].update(web="on_request"), "must be off", "local-first")
        self.rejected(lambda p: p["deny_tools"].remove("WebFetch"), "local-first must deny", "local-first")

    def test_every_missing_key_is_an_error(self):
        for key in profiles.SHAPE:
            self.rejected(lambda p: p.pop(key), f"{key}: missing")


class Narrowing(unittest.TestCase):
    def test_result_is_always_a_subset(self):
        everything = HOST["mcp_tools"] + ["mcp__payments__send", "Bash"]
        for profile_id, size in itertools.product(profiles.IDS, range(len(everything) + 1)):
            for task in itertools.combinations(everything, size):
                out = profiles.resolve(profiles.load(profile_id), HOST, task)
                self.assertLessEqual(set(out["tools"]), set(HOST["tools"]))
                self.assertLessEqual(set(out["mcp_tools"]), set(HOST["mcp_tools"]))
                self.assertLessEqual(set(HOST["deny"]), set(out["deny"]))
                self.assertNotIn("mcp__tracker__write", out["mcp_tools"])
                self.assertEqual(out["approval_gates"], HOST["approval_gates"])

    def test_sources(self):
        pick = lambda i, task=(): profiles.resolve(profiles.load(i), HOST, task)
        self.assertEqual(pick("economy")["mcp_tools"], [])
        self.assertEqual(pick("economy", ["mcp__tracker__get"])["mcp_tools"], ["mcp__tracker__get"])
        self.assertEqual(pick("deep")["mcp_tools"], ["mcp__tracker__get", "mcp__browser__open"])
        local = pick("local-first", ["mcp__tracker__get"])
        self.assertEqual((local["tools"], local["mcp_tools"]), (["Read", "Edit", "Bash"], []))
        self.assertEqual(local["unavailable_mcp_tools"], ["mcp__tracker__get"])

    def test_bad_host_fails_closed(self):
        profile = profiles.load("balanced")
        for key in HOST:
            with self.assertRaises(profiles.ProfileError):
                profiles.resolve(profile, {k: v for k, v in HOST.items() if k != key})
        for bad in (None, [], {**HOST, "allow": []}, {**HOST, "tools": "Read"}, {**HOST, "mcp_tools": ["mcp__tracker__*"]}):
            with self.assertRaises(profiles.ProfileError):
                profiles.resolve(profile, bad)

    def test_invalid_profile_is_never_resolved(self):
        profile = profiles.load("economy")
        profile["preserve"] = []
        with self.assertRaises(profiles.ProfileError):
            profiles.resolve(profile, HOST)


class RunPolicy(unittest.TestCase):
    def rejected(self, change, expected):
        policy = copy.deepcopy(profiles.load_policy())
        change(policy)
        self.assertIn(expected, "\n".join(profiles.validate_policy(policy)))

    def test_no_key_for_a_gate_a_permission_or_spending(self):
        for key in ("approval_gates", "merge", "deploy", "permission_mode", "allow_tools", "spend_limit", "skip_checks"):
            self.rejected(lambda p: p.update({key: True}), f"{key}: unknown key")
            self.rejected(lambda p: p["runs"]["deep@0.1.0"].update({key: True}), f"runs.deep@0.1.0.{key}: unknown key")

    def test_review_is_never_dropped_and_every_key_is_needed(self):
        for value in (None, "none", "self", ["independent"]):
            self.rejected(lambda p: p["runs"]["economy@0.1.0"].update(review=value), "review: invalid")
        for key in profiles.RUN_SHAPE:
            self.rejected(lambda p: p["runs"]["economy@0.1.0"].pop(key), f"{key}: missing")

    def test_it_covers_each_profile_at_its_current_version(self):
        self.rejected(lambda p: p["runs"].pop("deep@0.1.0"), "runs: missing deep@0.1.0")
        self.rejected(lambda p: p["runs"].update({"balanced@0.1.0": p["runs"].pop("balanced@0.2.0")}),
                      "runs: balanced@0.1.0 is not a shipped profile version")
        self.rejected(lambda p: p["runs"].update({"turbo@1.0.0": {}}), "runs: turbo@1.0.0 is not")

    def test_local_first_has_no_way_to_a_cloud_model(self):
        for change in ({"runs_on": "cloud"}, {"model": "sonnet"}, {"model_when_unclear": "opus"}, {"effort": "high"}):
            self.rejected(lambda p: p["runs"]["local-first@0.1.0"].update(change), "runs.local-first@0.1.0: ")
        self.rejected(lambda p: p["runs"]["balanced@0.2.0"].update(model="local"), "runs.balanced@0.2.0: ")
        with self.assertRaisesRegex(profiles.ProfileError, "private work"):
            profiles.choose_run(pin="local-first", model="opus")

    def test_a_pin_beats_the_repository_which_beats_balanced(self):
        pick = lambda **kw: (lambda run: (run["profile"], run["chosen_by"]))(profiles.choose_run(**kw))
        self.assertEqual(pick(), ("balanced@0.2.0", "default"))
        self.assertEqual(pick(repo_default="economy"), ("economy@0.1.0", "repository"))
        self.assertEqual(pick(pin="deep", repo_default="economy"), ("deep@0.1.0", "pin"))

    def test_leaving_deep_or_local_first_needs_approval(self):
        for kept in ("deep", "local-first"):
            for pin in set(profiles.IDS) - {kept}:
                with self.assertRaisesRegex(profiles.ProfileError, "approval"):
                    profiles.choose_run(pin=pin, repo_default=kept)
            self.assertEqual(profiles.choose_run(pin=kept, repo_default=kept)["chosen_by"], "pin")
        run = profiles.choose_run(pin="economy", repo_default="local-first", leave_approved=True)
        self.assertIn("left the repository default local-first with approval", run["record"])

    def test_the_strong_checks_stay(self):
        for key, change in (
            ("deep@0.1.0", {"review": "independent"}),
            ("deep@0.1.0", {"verification": "focused"}),
            ("local-first@0.1.0", {"review": "independent"}),
            ("local-first@0.1.0", {"verification": "focused"}),
            ("economy@0.1.0", {"verification": "cited_lines"}),
            ("economy@0.1.0", {"review": "independent_local"}),
        ):
            self.rejected(lambda p: p["runs"][key].update(change), f"runs.{key}: ")

    def test_the_shipped_table(self):
        keys = ("model", "model_when_unclear", "effort", "review", "verification", "runs_on")
        shipped = {ref: tuple(run[k] for k in keys) for ref, run in profiles.load_policy()["runs"].items()}
        self.assertEqual(shipped, {
            "economy@0.1.0": ("sonnet", None, "medium", "independent", "focused", "cloud"),
            "balanced@0.2.0": ("sonnet", "opus", "medium", "independent", "focused", "cloud"),
            "deep@0.1.0": ("opus", None, "high", "blind_reconciled", "focused_and_receipts", "cloud"),
            "local-first@0.1.0": ("local", None, None, "independent_local", "cited_lines", "local"),
        })

    def test_an_unclear_task_and_a_cloud_run_pinned_to_local(self):
        run = profiles.choose_run(unclear=True)
        self.assertEqual((run["model"], run["model_when_unclear"]), ("opus", None))
        self.assertIn("requested model opus (task unclear), effort medium; cloud run", run["record"])
        self.assertEqual(profiles.choose_run(pin="economy", unclear=True)["model"], "sonnet")
        self.assertEqual(profiles.choose_run(model="opus[1m]")["model"], "opus[1m]")
        for name in ("local", "Local", "local[1m]", "ollama/qwen3:8b"):
            with self.assertRaisesRegex(profiles.ProfileError, "local-first"):
                profiles.choose_run(pin="deep", model=name)

    def test_the_line_to_record_says_what_was_asked_for(self):
        self.assertEqual(
            profiles.choose_run()["record"],
            "profile balanced@0.2.0 (default); run-policy 0.1.0; requested model sonnet, effort medium; cloud run",
        )
        pinned = profiles.choose_run(pin="deep", model="claude-opus-5-6")
        self.assertEqual((pinned["model"], pinned["model_when_unclear"]), ("claude-opus-5-6", None))
        self.assertEqual(
            pinned["record"],
            "profile deep@0.1.0 (pin); run-policy 0.1.0; requested model claude-opus-5-6 (pinned), effort high; cloud run",
        )
        local = profiles.choose_run(pin="local-first")["record"]
        self.assertEqual(local, "profile local-first@0.1.0 (pin); run-policy 0.1.0; requested model local; local run")
        for name in ("", "a b", "opus\nprofile deep@0.1.0", "-x", "o" * 90):
            with self.assertRaises(profiles.ProfileError):
                profiles.choose_run(model=name)

    def test_moving_up_to_deep_needs_approval(self):
        profile = copy.deepcopy(profiles.load("balanced"))
        profile["escalation"]["requires_approval"] = False
        self.assertIn("moving up to deep needs approval", "\n".join(profiles.validate(profile)))


class Cli(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True)

    def test_validate_fails_on_a_bad_shipped_map(self):
        with tempfile.TemporaryDirectory() as tmp:
            for source in profiles.PROFILE_DIR.glob("*.json"):
                (Path(tmp) / source.name).write_bytes(source.read_bytes())
            path = Path(tmp) / profiles.POLICY_FILE
            policy = json.loads(path.read_text(encoding="utf-8"))
            policy["runs"]["deep@0.1.0"]["review"] = "independent"
            path.write_text(json.dumps(policy), encoding="utf-8")
            out = io.StringIO()
            with mock.patch.object(profiles, "PROFILE_DIR", Path(tmp)), \
                    mock.patch.object(sys, "argv", ["profiles.py", "validate"]), contextlib.redirect_stdout(out):
                code = profiles.main()
        self.assertEqual((code, "FAIL: run-policy.json" in out.getvalue()), (1, True))

    def test_validate_and_resolve(self):
        validated = self.run_cli("validate")
        self.assertEqual((validated.returncode, "PASS: run-policy.json" in validated.stdout), (0, True))
        ran = self.run_cli("run", "--repo-default", "economy")
        self.assertEqual((ran.returncode, json.loads(ran.stdout)["profile"]), (0, "economy@0.1.0"))
        self.assertEqual(self.run_cli("run", "--pin", "local-first", "--model", "opus").returncode, 1)
        self.assertEqual(self.run_cli("run", "--pin", "turbo").returncode, 2)
        leave = ("run", "--repo-default", "local-first", "--pin", "economy")
        self.assertEqual(self.run_cli(*leave).returncode, 1)
        self.assertEqual(self.run_cli(*leave, "--leave-approved").returncode, 0)
        every_file = sorted(str(p) for p in profiles.PROFILE_DIR.glob("*.json"))
        self.assertEqual(self.run_cli("validate", *every_file).returncode, 0)
        with tempfile.TemporaryDirectory() as tmp:
            host, bad, dup = (Path(tmp) / n for n in ("host.json", "bad.json", "dup.json"))
            host.write_text(json.dumps(HOST), encoding="utf-8")
            bad.write_text("{", encoding="utf-8")
            dup.write_text('{"schema": "x", "schema": "cw.profile.v1"}', encoding="utf-8")
            out = self.run_cli("resolve", "economy", "--host", str(host), "--task-mcp", "mcp__tracker__get")
            self.assertEqual(json.loads(out.stdout)["profile"], "economy@0.1.0")
            self.assertEqual(self.run_cli("resolve", "economy", "--host", str(bad)).returncode, 1)
            self.assertEqual(self.run_cli("validate", str(bad)).returncode, 1)
            self.assertIn("duplicate JSON key", self.run_cli("validate", str(dup)).stdout)
        listed = json.loads(self.run_cli("list", "--json").stdout)
        self.assertEqual(listed["schema"], "cw.profile.v1")
        self.assertEqual([p["id"] for p in listed["profiles"]], ["economy", "balanced", "deep", "local-first"])
        for entry in listed["profiles"]:
            data = json.loads((profiles.PROFILE_DIR / f"{entry['id']}.json").read_text(encoding="utf-8"))
            self.assertEqual(entry["ref"], f"{data['id']}@{data['version']}")
            self.assertEqual(entry["version"], data["version"])
        self.assertEqual(self.run_cli("resolve", "turbo", "--host", "x").returncode, 2)


if __name__ == "__main__":
    unittest.main()
