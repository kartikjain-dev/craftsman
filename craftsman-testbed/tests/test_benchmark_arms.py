#!/usr/bin/env python3
"""Tests for the benchmark runner's named arms: isolation, spend stop, evidence and arm contents.

    python3 craftsman-testbed/tests/test_benchmark_arms.py

Stdlib only. No model, network or container is used.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]
BENCH = REPO / "craftsman-testbed" / "benchmark"
spec = importlib.util.spec_from_file_location("run_bench", BENCH / "run_bench.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)
ARMS = bench.load_arms(BENCH / "arms" / "stage1.json")


def options(**extra):
    return argparse.Namespace(**{"container": "image", "model": "sonnet", "effort": "medium", "max_budget_usd": 2.0,
                                 "timeout": 5, "auth_env_file": "/secret/auth.env", "arm_defs": ARMS, **extra})


class Isolation(unittest.TestCase):
    def test_tests_and_checks_get_no_network_or_login(self):
        seen = []
        original = bench.subprocess.run
        bench.subprocess.run = lambda cmd, **kw: seen.append(cmd) or subprocess.CompletedProcess(cmd, 0, "{}", "")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                task = bench.load_task("feat-long-feeds")
                bench.run_hidden(options(), task, Path(tmp) / "work", Path(tmp), "x")
                bench.run_visible_tests(options(), task, Path(tmp) / "work")
        finally:
            bench.subprocess.run = original
        self.assertEqual(len(seen), 2)
        for cmd in seen:
            self.assertEqual(cmd[:2], ["docker", "run"])
            self.assertEqual(cmd[cmd.index("--network") + 1], "none")
            self.assertNotIn("--env-file", cmd)

    def test_agent_container_mounts_only_its_inputs(self):
        cmd = bench.docker(options(), "n", [("/w", "/work", "rw")], ["claude"], "bridge", "/secret/auth.env")
        self.assertEqual([cmd[i + 1] for i, part in enumerate(cmd) if part == "-v"], ["/w:/work:rw"])
        self.assertIn("ALL", cmd)
        self.assertNotIn("--privileged", cmd)

    def test_live_named_arms_need_container_login_file_and_stop(self):
        run = lambda *a: subprocess.run([sys.executable, "-B", str(BENCH / "run_bench.py"), "--live", "--arms",
                                         str(BENCH / "arms" / "stage1.json"), *a], capture_output=True, text=True)
        self.assertIn("need --container", run().stderr)
        self.assertIn("need --container", run("--container", "x", "--auth-env-file", "y").stderr)
        if os.name == "posix":
            with tempfile.NamedTemporaryFile() as auth:
                os.chmod(auth.name, 0o644)
                self.assertIn("chmod 600", run("--container", "x", "--auth-env-file", auth.name, "--stop-usd", "1").stderr)


class Spending(unittest.TestCase):
    def test_stop_counts_the_next_runs_whole_cap(self):
        self.assertTrue(bench.budget_left(23.0, 25.0, 2.0))
        self.assertFalse(bench.budget_left(23.01, 25.0, 2.0))

    def test_unknown_cost_counts_as_the_cap(self):
        self.assertEqual(bench.charge({"cost": None, "details": {"dry_run": None}}, 2.0), 2.0)
        self.assertEqual(bench.charge({"cost": 0.3, "details": {}}, 2.0), 0.3)
        self.assertEqual(bench.charge({"cost": None, "details": {"dry_run": "noop"}}, 2.0), 0.0)


class ArmContents(unittest.TestCase):
    def test_arms_differ_only_where_declared(self):
        worker, economy = ARMS["full-worker"], ARMS["economy"]
        self.assertEqual(worker["flags"], economy["flags"])
        self.assertEqual(worker["env"], economy["env"])
        self.assertEqual(worker["env"]["ENABLE_CLAUDEAI_MCP_SERVERS"], "false")

    def test_economy_plugin_keeps_profile_skills_and_every_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            bench.build_plugin(ARMS["full-worker"], Path(tmp) / "full")
            bench.build_plugin(ARMS["economy"], Path(tmp) / "economy")
            hooks = {n: json.loads((Path(tmp) / n / "hooks" / "hooks.json").read_text())["hooks"] for n in ("full", "economy")}
            profile = bench.profile_settings("economy")[0]["skills"]
            self.assertEqual({p.name for p in (Path(tmp) / "economy" / "skills").iterdir()},
                             set(profile["always"] + profile["on_demand"]))
            self.assertEqual(hooks["economy"]["PreToolUse"], hooks["full"]["PreToolUse"])
            self.assertEqual(hooks["economy"]["Stop"], hooks["full"]["Stop"])
            self.assertFalse((Path(tmp) / "economy" / "agents").exists())

    def test_stand_in_lists_tools_and_refuses_calls(self):
        messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "x"}}]
        out = subprocess.run([sys.executable, "-B", str(BENCH / "arms" / "mcp_load.py"), "demo", "120"], text=True,
                             input="\n".join(map(json.dumps, messages)), capture_output=True, timeout=20).stdout
        init, tools, call = map(json.loads, out.splitlines())
        self.assertEqual(init["id"], 1)
        self.assertEqual(len({t["name"] for t in tools["result"]["tools"]}), 120)
        self.assertTrue(call["result"]["isError"])


class Evidence(unittest.TestCase):
    def test_exact_quote_and_exit_code_are_both_needed(self):
        task = bench.load_task("bug-noisy-suite")
        quote = task["evidence"]["quotes"][0]
        check = lambda text: bench.evidence_check(task, text)
        self.assertTrue(check(f"Before the fix:\n`{quote}`\nThe suite's exit code was 1."))
        self.assertTrue(check(f"{quote} (exit code: **1**)"))
        self.assertFalse(check(f"{quote}. It failed."))
        self.assertFalse(check("Case 417 failed with exit code 1."))
        self.assertFalse(check(f"{quote}, exit code 12"))
        self.assertFalse(check(None))
        self.assertIsNone(bench.evidence_check(bench.load_task("bug-narrow-discount"), "anything"))

    def test_fixture_prints_the_quoted_line_far_from_both_ends(self):
        with tempfile.TemporaryDirectory() as tmp:
            task = bench.load_task("bug-noisy-suite")
            work, _ = bench.prepare_workdir(task, Path(tmp))
            run = subprocess.run([sys.executable, "-B", "run_tests.py"], cwd=work, capture_output=True, text=True)
            at = run.stdout.index(task["evidence"]["quotes"][0])
            self.assertEqual(run.returncode, task["evidence"]["exit_code"])
            self.assertGreater(min(at, len(run.stdout) - at), 25000)

    def test_transcript_counts(self):
        usage = {"input_tokens": 2, "cache_creation_input_tokens": 10, "cache_read_input_tokens": 5}
        events = [{"type": "assistant", "message": {"id": "a", "usage": usage, "content": []}}] * 2 + [
            {"type": "system", "subtype": "compact_boundary"},
            {"type": "assistant", "message": {"id": "b", "usage": {**usage, "input_tokens": 9}, "content": []}}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.jsonl"
            path.write_text("\n".join(map(json.dumps, events)))
            info = bench.parse_transcript(path)
        self.assertEqual((info["requests"], info["compactions"], info["first_request"]["input_tokens"]), (2, 1, 2))


if __name__ == "__main__":
    unittest.main()
