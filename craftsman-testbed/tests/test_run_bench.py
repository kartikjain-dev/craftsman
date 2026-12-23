#!/usr/bin/env python3
"""What run_bench.py records about models and tokens, using a fake CLI. No model, no network.

    python3 craftsman-testbed/tests/test_run_bench.py

The stream follows the documented shape (code.claude.com/docs, headless and Agent SDK reference), not a
captured run: an assistant message names its model, and parent_tool_use_id the agent call it belongs to.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

BENCH = Path(__file__).resolve().parents[1] / "benchmark"
sys.path.insert(0, str(BENCH))
sys.dont_write_bytecode = True
import compare_models as cm  # noqa: E402
import run_bench as rb  # noqa: E402

OPUS, SONNET = "claude-opus-5-6", "claude-sonnet-5-6"


def usage(inp, out, create, read):
    return {"inputTokens": inp, "outputTokens": out, "cacheCreationInputTokens": create, "cacheReadInputTokens": read}


def message(model, *blocks, parent=None, read=0):
    return {"type": "assistant", "parent_tool_use_id": parent,
            "message": {"model": model, "content": list(blocks), "usage": {"cache_read_input_tokens": read}}}


def agent_call(cid, kind, **extra):
    return {"type": "tool_use", "id": cid, "name": "Agent", "input": dict({"subagent_type": kind}, **extra)}


TEXT = {"type": "text", "text": "ok"}


def stream(*messages, models=None, **result):
    return [{"type": "system", "subtype": "init", "model": OPUS, "tools": ["Read", "Edit"], "mcp_servers": [],
             "plugins": [{"name": "craftsman"}]}, *messages,
            dict({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.1,
                  "usage": {"input_tokens": 1, "output_tokens": 1, "cache_creation_input_tokens": 1, "cache_read_input_tokens": 1},
                  "modelUsage": {OPUS: usage(10, 20, 30, 40)} if models is None else models}, **result)]


class Record(unittest.TestCase):
    """one_run() with a fake `claude`; returns the record."""
    maxDiff = None

    def record(self, events, arm="craftsman", model=OPUS, effort="medium", label=None, env=None, also="true"):
        if os.name == "nt":
            self.skipTest("the fake CLI is a shell script, which Windows can't start")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "events").write_text("".join(json.dumps(e) + "\n" for e in events))
            fake = tmp / "claude"
            fake.write_text(f"#!/bin/sh\n[ \"$1\" = --version ] && {{ echo '9.9.9 (fake)'; exit 0; }}\ncp -R '{BENCH}/tasks/bug-narrow-discount/hidden/solution/.' .\n"
                            f"printf '%s\\n' \"$@\" > '{tmp}/argv'\n{also}\ncat '{tmp}/events'\n")
            fake.chmod(0o755)
            argv = ["run_bench.py", "--live", "--task", "bug-narrow-discount", "--arm", arm, "--model", model, "--claude", str(fake),
                    "--out", str(tmp / "out")] + (["--effort", effort] if effort else []) + (["--label", label] if label else [])
            clean = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
            with mock.patch.object(sys, "argv", argv), mock.patch.dict(os.environ, dict(clean, **(env or {})), clear=True), \
                    mock.patch("builtins.print"):
                rb.main()
            self.argv = (tmp / "argv").read_text().splitlines()
            self.transcript = "".join(p.read_text() for p in (tmp / "out").rglob("transcript.jsonl"))
            return json.loads((tmp / "out" / "runs.jsonl").read_text())

    def evidence(self, *a, **k):
        return self.record(*a, **k)["details"]["model_evidence"]

    def test_tokens_include_specialists(self):
        r = self.record(stream(message(OPUS, TEXT), models={OPUS: usage(10, 20, 30, 40), SONNET: usage(1000, 200, 3000, 4000)}))
        self.assertEqual((r["input_tokens"], r["output_tokens"], r["cache_tokens"]), (1010, 220, 7070))
        self.assertEqual((r["details"]["cache_creation_tokens"], r["details"]["cache_read_tokens"]), (3030, 4040))

    def test_an_incomplete_count_is_unknown_not_zero(self):
        partial = usage(10, 20, 30, 40)
        del partial["cacheReadInputTokens"]
        r = self.record(stream(message(OPUS, TEXT), models={OPUS: partial}))
        self.assertEqual((r["input_tokens"], r["cache_tokens"], r["details"]["cache_read_tokens"]), (10, None, None))
        r = self.record(stream(message(OPUS, TEXT), models={}))
        self.assertEqual((r["input_tokens"], r["output_tokens"], r["cache_tokens"]), (None, None, None))

    def test_a_broken_usage_entry_makes_the_totals_unknown(self):
        for bad in (None, usage("10", 20, 30, 40), usage(True, 20, 30, 40), usage(-1, 20, 30, 40)):
            r = self.record(stream(message(OPUS, TEXT), models={OPUS: usage(10, 20, 30, 40), SONNET: bad}))
            self.assertIsNone(r["input_tokens"], bad)
            self.assertEqual((r["exit_status"], r["tests_pass"]), ("ok", True))

    def test_messages_no_agent_call_explains_are_no_evidence(self):
        skill = {"type": "tool_use", "id": "s1", "name": "Skill", "input": {"skill": "x"}}
        self.assertIsNone(self.evidence(stream(message(OPUS, skill), message(OPUS, TEXT, parent="s1"))))

    def test_a_cli_notice_is_not_a_model(self):
        ev = self.evidence(stream(message(OPUS, TEXT), message("<synthetic>", TEXT)))
        self.assertEqual((ev["parent"]["observed"], ev["fallback"]), (OPUS, False))

    def test_a_model_change_inside_a_specialist_is_a_fallback(self):
        ev = self.evidence(stream(message(OPUS, agent_call("a1", "craftsman:reviewer")), message(SONNET, TEXT, parent="a1"),
                                  message(OPUS, TEXT, parent="a1")))
        self.assertEqual((ev["fallback"], ev["specialists"][0]["observed"]), (True, OPUS))

    def test_effort_comes_from_the_call_then_the_agent_file(self):
        for kind, extra, effort in (("craftsman:reviewer", {}, "medium"), ("craftsman:reviewer", {"effort": "low"}, "low"),
                                    ("general-purpose", {}, "high")):
            ev = self.evidence(stream(message(OPUS, agent_call("a1", kind, **extra)), message(OPUS, TEXT, parent="a1")), effort="high")
            self.assertEqual(ev["specialists"][0]["effort_requested"], effort, kind)

    def test_an_agent_defined_elsewhere_has_no_known_request(self):
        r = self.record(stream(message(OPUS, agent_call("a1", "Explore")), message(OPUS, TEXT, parent="a1")))
        self.assertIsNone(r["details"]["model_evidence"]["specialists"][0]["requested"])
        self.assertEqual(cm.evidence_label(r)[0], "unknown")

    def test_an_agent_file_that_says_inherit(self):
        with mock.patch.object(rb.pathlib.Path, "read_text", return_value="---\nmodel: inherit\neffort: low\n---\n"):
            self.assertEqual(rb.agent_defaults("craftsman:reviewer"), (None, "low"))

    def test_saved_artifacts_are_redacted_even_when_the_stream_is_odd(self):
        home = str(Path.home())
        for odd in ([], [["a list"]], [message(OPUS, TEXT, parent={"a": 1})]):
            r = self.record(stream(message(OPUS, {"type": "text", "text": home}), *odd))
            self.assertIn("~", self.transcript)
            self.assertNotIn(home, self.transcript, odd)
            self.assertNotIn(home, json.dumps(r))
            self.assertEqual(r["exit_status"], "ok", odd)

    def test_a_failure_after_the_agent_run_still_redacts(self):
        home = str(Path.home())
        for step in ("run_hidden", "run_visible_tests", "diff_stats", "parse_transcript"):
            real, calls = getattr(rb, step), []

            def broken(*a, **k):
                calls.append(1)
                if len(calls) == 2 or step in ("diff_stats", "parse_transcript"):  # the call after the agent run
                    raise OSError(home)
                return real(*a, **k)
            with self.subTest(step=step), mock.patch.object(rb, step, broken):
                r = self.record(stream(message(OPUS, {"type": "text", "text": home})))
                self.assertEqual(r["exit_status"], "harness_error")
                self.assertIn("~", self.transcript)
                self.assertNotIn(home, self.transcript + json.dumps(r))

    def test_a_file_that_is_not_utf8_does_not_lose_the_run(self):
        r = self.record(stream(message(OPUS, TEXT)), also="printf 'caf\\351\\n' > notes.txt")
        self.assertEqual((r["exit_status"], r["tests_pass"]), ("ok", True))
        self.assertIn("notes.txt", r["changed_files"])

    def test_parent_only(self):
        r = self.record(stream(message(OPUS, TEXT)))
        self.assertEqual(r["details"]["model_evidence"],
                         {"parent": {"requested": OPUS, "observed": OPUS, "effort_requested": "medium", "effort_observed": None},
                          "specialists": [], "overrides": [], "fallback": False})
        self.assertEqual(cm.evidence_label(r)[0], "parent-only")
        self.assertIn("--forward-subagent-text", self.argv)
        self.assertNotIn("--no-session-persistence", self.argv)  # the effort is read from the saved session

    def test_a_specialist_is_matched_to_its_call(self):
        both = {OPUS: usage(1, 1, 1, 1), SONNET: usage(1, 1, 1, 1)}
        r = self.record(stream(message(OPUS, agent_call("a1", "craftsman:reviewer")), message(SONNET, TEXT, parent="a1"), models=both))
        spec = r["details"]["model_evidence"]["specialists"]
        self.assertEqual(spec, [{"agent": "craftsman:reviewer", "requested": "sonnet", "observed": SONNET,
                                 "effort_requested": "medium", "effort_observed": None}])
        self.assertEqual(cm.evidence_label(r)[0], "mixed")

    def test_the_model_asked_for_in_the_call_wins(self):
        ev = self.evidence(stream(message(OPUS, agent_call("a1", "craftsman:reviewer", model="opus")), message(OPUS, TEXT, parent="a1")))
        self.assertEqual(ev["specialists"][0]["requested"], "opus")

    def test_an_agent_without_its_own_model_inherits_the_one_that_called_it(self):
        ev = self.evidence(stream(message(OPUS, agent_call("a1", "craftsman:reviewer")),
                                  message(SONNET, agent_call("a2", "general-purpose"), parent="a1"), message(SONNET, TEXT, parent="a2")))
        self.assertEqual([(s["agent"], s["requested"], s["effort_requested"]) for s in ev["specialists"]],
                         [("craftsman:reviewer", "sonnet", "medium"), ("general-purpose", "sonnet", "medium")])

    def test_a_silent_specialist_is_unknown(self):
        r = self.record(stream(message(OPUS, agent_call("a1", "craftsman:reviewer"))))
        self.assertIsNone(r["details"]["model_evidence"]["specialists"][0]["observed"])
        self.assertEqual(cm.evidence_label(r)[0], "unknown")

    def test_a_model_change_inside_one_agent_is_a_fallback(self):
        both = {OPUS: usage(1, 1, 1, 1), SONNET: usage(1, 1, 1, 1)}
        r = self.record(stream(message(OPUS, TEXT), message(SONNET, TEXT), models=both))
        self.assertIs(r["details"]["model_evidence"]["fallback"], True)
        self.assertNotIn(cm.evidence_label(r)[0], ("parent-only", "mixed"))

    def test_no_transcript_is_no_evidence(self):
        self.assertIsNone(self.evidence([]))

    def test_overrides_are_named_without_their_values(self):
        env = {"CLAUDE_CODE_SUBAGENT_MODEL": "secret-canary", "ANTHROPIC_BASE_URL": "http://u:secret-canary@h", "ANTHROPIC_MODEL": ""}
        r = self.record(stream(message(OPUS, TEXT)), env=env)
        self.assertEqual(r["details"]["model_evidence"]["overrides"], ["ANTHROPIC_BASE_URL", "CLAUDE_CODE_SUBAGENT_MODEL"])
        self.assertNotIn("canary", json.dumps(r))

    def test_tools_cache_state_and_label(self):
        r = self.record(stream(message(OPUS, TEXT, read=500)), label="new-brief")
        self.assertEqual((r["details"]["tools"], r["details"]["cache_state"], r["arm"]), (["Edit", "Read"], "warm", "craftsman-new-brief"))
        self.assertEqual(self.record(stream(message(OPUS, TEXT)))["details"]["cache_state"], "cold")
        self.assertIsNone(self.record([])["details"]["cache_state"])
        no_usage = message(OPUS, TEXT)
        del no_usage["message"]["usage"]
        self.assertIsNone(self.record(stream(no_usage))["details"]["cache_state"])

    def test_a_bad_label_is_refused(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            self.record(stream(), label="../x")

    def saved_session(self, config, parent, specialist=None):
        """The files the CLI keeps for a session: one per agent, each reply stamped with its effort."""
        sid = "11111111-2222-3333-4444-555555555555"
        folder = config / "projects" / "work" / sid / "subagents"
        folder.mkdir(parents=True, exist_ok=True)
        replies = lambda efforts: "".join(json.dumps({"type": "assistant", "message": {}, **({"effort": e} if e else {})}) + "\n"
                                          for e in efforts)
        # A CLI notice and a reply in an unexpected shape, which must not change what is read.
        odd = [{"type": "assistant", "effort": "low", "message": {"model": "<synthetic>"}},
               {"type": "assistant", "effort": parent[0], "message": "text"}]
        (folder.parent.with_suffix(".jsonl")).write_text(replies(parent) + "".join(json.dumps(o) + "\n" for o in odd))
        if specialist:
            (folder / "agent-1.meta.json").write_text(json.dumps({"toolUseId": "t1"}))
            (folder / "agent-1.jsonl").write_text(replies(specialist))
        return sid

    def saved(self, parent, specialist=None, session=None, **k):
        with tempfile.TemporaryDirectory() as config:
            sid = self.saved_session(Path(config), parent, specialist)
            events = stream(message(OPUS, agent_call("t1", "craftsman:coder")), message(OPUS, TEXT, parent="t1"))
            events[0]["session_id"] = session or sid
            evidence = self.evidence(events, env={"CLAUDE_CONFIG_DIR": config}, **k)
            self.left = sorted(p.name for p in Path(config).rglob("*.jsonl"))
        return evidence

    def test_effort_is_read_from_the_saved_session_and_the_session_removed(self):
        e = self.saved(["medium", "medium"], ["high"])
        self.assertEqual(e["parent"]["effort_observed"], "medium")
        self.assertEqual([s["effort_observed"] for s in e["specialists"]], ["high"])
        self.assertEqual(self.left, [])

    def test_replies_that_disagree_give_no_effort(self):
        e = self.saved(["medium", "high"])
        self.assertIsNone(e["parent"]["effort_observed"])

    def test_a_reply_without_an_effort_gives_no_effort(self):
        self.assertIsNone(self.saved(["medium", None])["parent"]["effort_observed"])

    def test_only_the_run_own_session_is_removed(self):
        with tempfile.TemporaryDirectory() as config:
            others = []
            for project in ("work", "other"):
                other = Path(config) / "projects" / project / "99999999-2222-3333-4444-555555555555"
                (other / "subagents").mkdir(parents=True)
                for path in (other.with_suffix(".jsonl"), other / "subagents" / "agent-9.jsonl"):
                    path.write_text("{}\n")
                    others.append(path)
            events = stream(message(OPUS, TEXT))
            events[0]["session_id"] = self.saved_session(Path(config), ["medium"], ["high"])
            self.record(events, env={"CLAUDE_CONFIG_DIR": config})
            self.assertEqual(sorted(Path(config).rglob("*.jsonl")), sorted(others))

    def test_a_run_that_fails_after_the_agent_still_removes_its_session(self):
        with tempfile.TemporaryDirectory() as config, mock.patch.object(rb, "diff_stats", side_effect=RuntimeError("boom")):
            events = stream(message(OPUS, TEXT))
            events[0]["session_id"] = self.saved_session(Path(config), ["medium"])
            record = self.record(events, env={"CLAUDE_CONFIG_DIR": config})
            self.assertEqual(record["exit_status"], "harness_error")
            self.assertEqual(list(Path(config).rglob("*")), [Path(config) / "projects"])

    def test_a_session_id_that_is_not_one_touches_no_file(self):
        e = self.saved(["medium"], session="*")
        self.assertIsNone(e["parent"]["effort_observed"])
        self.assertEqual(self.left, ["11111111-2222-3333-4444-555555555555.jsonl"])

    def test_runner_records_with_a_saved_effort_are_counted(self):
        recs = []
        with tempfile.TemporaryDirectory() as config:
            for arm, model in (("a", "claude-opus-5-5"), ("b", OPUS)):
                for i in range(2):
                    events = stream(message(model, TEXT), models={model: usage(10, 20, 30, 40)})
                    events[0]["session_id"] = self.saved_session(Path(config), ["medium"])
                    r = self.record(events, model=model, env={"CLAUDE_CONFIG_DIR": config})
                    recs.append(dict(r, arm=arm, run_id=f"{arm}{i}", details=dict(r["details"], harness_sha="c" * 40)))
        self.assertEqual(cm.compare(recs, "a", "b", "model", 2)[0]["reasons"], [])

    def test_the_scorer_reads_runner_records(self):
        """Everything matches; these runs saved no session, so only the missing effort keeps them from counting."""
        recs = []
        for arm, model in (("a", "claude-opus-5-5"), ("b", OPUS)):
            for i in range(2):
                r = self.record(stream(message(model, TEXT), models={model: usage(10, 20, 30, 40)}), model=model)
                recs.append(dict(r, arm=arm, run_id=f"{arm}{i}", details=dict(r["details"], harness_sha="c" * 40)))
        reasons = cm.compare(recs, "a", "b", "model", 2)[0]["reasons"]
        self.assertEqual({x.split(": ")[-1] for x in reasons},
                         {"the requested effort was not observed", "observed parent effort is not recorded for every run"})


@unittest.skipIf(os.name == "nt", "POSIX signals, ps and a shell script as the fake CLI")
class Interrupted(unittest.TestCase):
    """Stopping the runner must stop the agent too: it would keep spending and write after the redaction."""

    @staticmethod
    def alive(pid):
        return subprocess.run(["ps", "-o", "stat=", "-p", pid], capture_output=True, text=True).stdout.strip()[:1] not in ("", "Z")

    def stop(self, sig, nohup=False):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            fake = tmp / "claude"
            # A child of the agent (a tool it runs) must go as well.
            fake.write_text(f"#!/bin/sh\n[ \"$1\" = --version ] && {{ echo fake; exit 0; }}\necho \"$HOME/early\"\nsleep 30 &\n"
                            f"echo \"$$ $!\" > '{tmp}/pids.new'; mv '{tmp}/pids.new' '{tmp}/pids'\nsleep 1\necho \"$HOME/late\"\nwait\n")
            fake.chmod(0o755)
            env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
            runner = subprocess.Popen([sys.executable, "-B", str(BENCH / "run_bench.py"), "--live", "--task", "bug-narrow-discount",
                                       "--arm", "baseline", "--model", OPUS, "--claude", str(fake), "--out", str(tmp / "out")],
                                      env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                      # a background shell starts its jobs with SIGINT ignored
                                      preexec_fn=lambda: [signal.signal(s, signal.SIG_IGN if nohup and s == signal.SIGHUP else signal.SIG_DFL)
                                                          for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)])
            pids = []
            try:
                deadline = time.monotonic() + 30
                while not (tmp / "pids").exists():
                    self.assertIsNone(runner.poll(), "the runner ended before the agent started")
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.05)
                pids = (tmp / "pids").read_text().split()
                if nohup:
                    runner.send_signal(signal.SIGHUP)
                    time.sleep(0.5)
                    self.assertIsNone(runner.poll(), "nohup must keep the run going")
                runner.send_signal(sig)
                self.assertEqual(runner.wait(timeout=30), 128 + sig)  # its own handler ran
                time.sleep(1.2)  # longer than the agent waits before its late line
                left = [p for p in pids if self.alive(p)]
                saved = "".join(p.read_text(errors="replace") for p in (tmp / "out").rglob("transcript.jsonl"))
            finally:
                runner.kill()
                runner.wait()
                for p in filter(self.alive, pids):
                    os.kill(int(p), signal.SIGKILL)
            self.assertEqual(left, [])
            self.assertEqual(saved, "~/early\n")

    def test_ctrl_c(self):
        self.stop(signal.SIGINT)

    def test_ctrl_backslash(self):
        self.stop(signal.SIGQUIT)

    def test_a_second_signal_does_not_cut_the_cleanup_short(self):
        saved = {s: signal.getsignal(s) for s in rb.STOP_SIGNALS}
        try:
            for first in rb.STOP_SIGNALS:
                for s in rb.STOP_SIGNALS:
                    signal.signal(s, signal.SIG_DFL)
                with self.assertRaises(SystemExit) as stopped:
                    rb.stop(first, None)
                self.assertEqual(stopped.exception.code, 128 + first)
                self.assertEqual({signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)},
                                 {signal.SIG_IGN})
        finally:
            for s, handler in saved.items():
                signal.signal(s, handler)

    def test_terminated(self):
        self.stop(signal.SIGTERM)

    def test_terminal_closed(self):
        self.stop(signal.SIGHUP)

    def test_nohup_keeps_the_run_until_it_is_stopped(self):
        self.stop(signal.SIGTERM, nohup=True)


if __name__ == "__main__":
    unittest.main()
