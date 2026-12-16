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

    def test_host_diff_ignores_git_config_the_agent_wrote(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, marker = Path(tmp), Path(tmp) / "ran"
            task = bench.load_task("bug-narrow-discount")
            work, base = bench.prepare_workdir(task, root)
            bad = f"touch {marker}; false"
            for key in ("core.fsmonitor", "diff.external", "diff.x.textconv", "filter.x.clean"):
                subprocess.run(["git", "-C", str(work), "config", key, bad], check=True)
            (work / ".gitattributes").write_text("*.py diff=x filter=x\n")
            (work / "pricing.py").write_text("changed = True\n")
            stats = bench.diff_stats(work, base, root, task["relevant_files"])
            self.assertFalse(marker.exists(), "agent-written git config ran on the host")
            self.assertIn("pricing.py", stats[2])
            self.assertIn("changed = True", (root / "patch.diff").read_text())

    def test_live_named_arms_need_container_login_file_and_stop(self):
        run = lambda *a: subprocess.run([sys.executable, "-B", str(BENCH / "run_bench.py"), "--live", "--arms",
                                         str(BENCH / "arms" / "stage1.json"), *a], capture_output=True, text=True)
        self.assertIn("need --container", run().stderr)
        self.assertIn("need --container", run("--container", "x", "--auth-env-file", "y").stderr)
        if os.name == "posix":
            with tempfile.NamedTemporaryFile() as auth:
                os.chmod(auth.name, 0o644)
                self.assertIn("chmod 600", run("--container", "x", "--auth-env-file", auth.name, "--stop-usd", "1").stderr)


class LoginFile(unittest.TestCase):
    def test_only_one_complete_token_line_is_accepted_and_nothing_is_echoed(self):
        good = "CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-" + "Zq9" * 31 + "Zq"
        bad = {"cut short": good[:24 + 80], "wrapped": good[:24 + 80] + "\n" + good[24 + 80:], "empty": "", "no name": good[24:],
               "quoted": good.replace("=", '="', 1) + '"', "extra variable": good + "\nOTHER=1\n", "trailing space": good + " ",
               "api key": good.replace("oat01", "api03"), "two tokens": good + "\n" + good}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "auth.env"
            for name, text in {"good": good, "newline": good + "\n", **bad}.items():
                path.write_bytes(text.encode())  # no newline translation on Windows
                path.chmod(0o600)
                problem = bench.auth_file_problem(path)
                self.assertEqual(problem is None, name not in bad, name)
                self.assertNotIn("Zq9", problem or "")


class Spending(unittest.TestCase):
    def test_stop_counts_the_next_runs_whole_cap(self):
        self.assertTrue(bench.budget_left(22.5, 25.0, 2.0))
        self.assertFalse(bench.budget_left(22.51, 25.0, 2.0))

    def test_unknown_cost_counts_as_the_cap(self):
        self.assertEqual(bench.charge({"cost": None, "details": {"dry_run": None}}, 2.0), 2.0)
        self.assertEqual(bench.charge({"cost": 0.3, "details": {}}, 2.0), 0.3)
        self.assertEqual(bench.charge({"cost": None, "details": {"dry_run": "noop"}}, 2.0), 0.0)


class Batch(unittest.TestCase):
    """Drives main() with a fake agent to check resuming, labels and early stops."""

    def batch(self, out, result, rounds="1", stop="25"):
        calls = []

        def agent(args, arm, task, work, root, art):
            calls.append(arm)
            text = json.dumps(result) if result else ""
            (art / "transcript.jsonl").write_text(text + "\nsk-ant-oat01-SECRETSECRET\n")
            if result is None:
                raise RuntimeError("boom")
            return "cli_exit_1" if not result or result.get("is_error") else "ok", 1.0

        auth = Path(out) / "auth.env"
        auth.write_text("CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-" + "a" * 95 + "\n")
        auth.chmod(0o600)
        saved = bench.run_agent, bench.docker, sys.argv
        bench.run_agent, bench.docker = agent, lambda a, n, m, c, *r, **k: ["true"]
        sys.argv = ["run_bench.py", "--live", "--arms", str(BENCH / "arms" / "stage1.json"), "--container", "x",
                    "--auth-env-file", str(auth), "--stop-usd", stop, "--max-budget-usd", "2", "--task",
                    "bug-narrow-discount", "--runs", rounds, "--out", str(out), "--claude", "true"]
        try:
            code = bench.main()
        finally:
            bench.run_agent, bench.docker, sys.argv = saved
        path = Path(out) / "runs.jsonl"
        return code, calls, [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def setUp(self):
        if os.name != "posix":
            self.skipTest("the login file mode check is POSIX only")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = tmp.name

    def test_resume_skips_finished_runs_and_keeps_the_total(self):
        ok = {"type": "result", "subtype": "success", "total_cost_usd": 1.0, "result": "done"}
        self.assertEqual(len(self.batch(self.out, ok)[1]), 2)
        code, calls, records = self.batch(self.out, ok, rounds="2")
        self.assertEqual((code, calls, len(records)), (0, ["economy", "full-worker"], 4))
        self.assertEqual(self.batch(self.out, ok, rounds="3", stop="6")[0], 3)

    def test_interrupted_run_is_recorded_and_charged(self):
        (Path(self.out) / "pending.json").write_text(json.dumps(
            {"task": "bug-narrow-discount", "arm": "full-worker", "round": 1, "run_id": "lost"}))
        ok = {"type": "result", "subtype": "success", "total_cost_usd": 1.0, "result": "done"}
        _, calls, records = self.batch(self.out, ok)
        self.assertEqual(calls, ["full-worker", "economy"], "the interrupted run is retried")
        self.assertEqual((records[0]["run_id"], records[0]["exit_status"], records[0]["cost"]), ("lost", "harness_error", None))
        (Path(self.out) / "pending.json").write_text(json.dumps(
            {"task": "bug-narrow-discount", "arm": "economy", "round": 1, "run_id": records[-1]["run_id"]}))
        self.assertEqual(len(self.batch(self.out, ok)[2]), 3, "a recorded run is not charged twice")

    def test_account_limit_is_labelled_and_stops(self):
        hit = {"type": "result", "subtype": "success", "is_error": True, "result": "You've hit your weekly limit", "total_cost_usd": 0.4}
        code, calls, records = self.batch(self.out, hit)
        self.assertEqual((code, len(calls), records[0]["exit_status"]), (4, 1, "account_blocked"))

    def test_crash_keeps_cost_and_redacts_the_token(self):
        code, calls, records = self.batch(self.out, None, rounds="3")
        self.assertEqual((code, len(calls)), (5, 2))
        self.assertEqual(records[0]["exit_status"], "harness_error")
        for path in Path(self.out).rglob("transcript.jsonl"):
            self.assertNotIn("SECRET", path.read_text())


class ArmContents(unittest.TestCase):
    def test_both_arms_get_the_evidence_sentence_and_only_one_is_terse(self):
        prompts = {}
        for name, arm in ARMS.items():
            cmd = bench.named_arm_cmd(options(), arm, "task")
            prompts[name] = cmd[cmd.index("--append-system-prompt") + 1]
        self.assertEqual(prompts["full-worker"], bench.EVIDENCE_PROMPT)
        self.assertEqual(prompts["economy"], "Keep prose terse. " + bench.EVIDENCE_PROMPT)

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
            self.assertFalse(list(Path(tmp).glob("*/.mcp.json")))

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
        self.assertFalse(check(f"{quote}. The suite exits non-zero (1 failed)."))
        self.assertTrue(check(f"{quote}, and the suite exited with status 1."))
        self.assertTrue(check(f"{quote} (exit 1)"))
        self.assertFalse(check(f"{quote}. The suite returned 1 failure."))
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
