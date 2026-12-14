"""Audit lifecycle checks using an isolated CRAFTSMAN_CONFIG_DIR."""

import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

PLUGIN = Path(__file__).resolve().parents[2] / "craftsman-plugin"
SCRIPT = PLUGIN / "scripts" / "state_audit.py"
BASH = os.environ.get("CRAFTSMAN_TEST_BASH", "bash")
SPEC = importlib.util.spec_from_file_location("state_audit", SCRIPT)
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)


class AuditCompletionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        config = Path(tmp.name) / "config"
        config.mkdir()
        env = patch.dict(os.environ, CRAFTSMAN_CONFIG_DIR=str(config), CRAFTSMAN_STATE_AUDIT_DAYS="30")
        env.start()
        self.addCleanup(env.stop)
        self.tsv = config / "state-audits.tsv"
        self.attempts = config / "state-audit-attempts.json"
        self.repo = Path(tmp.name, "project with spaces").resolve()
        subprocess.run(["git", "init", "-q", "--template=", str(self.repo)], check=True, capture_output=True)
        self.now = int(time.time())
        self.old = self.now - 31 * audit.DAY
        self.tsv.write_text(f"{self.repo}\t{self.old}\t0\n/other\t5\t6\n", encoding="utf-8")
        self.before = self.tsv.read_bytes()

    def helper(self, action, repo=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), action, str(repo or self.repo)],
            check=True, capture_output=True, text=True, timeout=10,
        )

    def load_skill(self, skill="craftsman:implicit-state-machines", args=None):
        tool_input = {"skill": skill}
        if args is not None:
            tool_input["args"] = args
        payload = {"tool_input": tool_input, "cwd": str(self.repo)}
        result = subprocess.run(
            [BASH, (PLUGIN / "hooks" / "pretooluse-skill-state-audit").as_posix()],
            input=json.dumps(payload), cwd=self.repo, capture_output=True,
            text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((result.stdout, result.stderr), ("", ""))

    def assert_attempt(self, status):
        attempt = json.loads(self.attempts.read_text(encoding="utf-8"))[str(self.repo)]
        self.assertEqual(attempt["status"], status)

    def assert_refused(self):
        before = self.tsv.read_bytes()
        result = self.helper("complete")
        self.assertEqual(result.stdout, "")
        self.assertIn("fresh start for this project", result.stderr)
        self.assertEqual(self.tsv.read_bytes(), before)

    def test_completion_requires_a_start_for_the_same_root(self):
        self.assert_refused()
        # A separate repository may have an active start without authorizing this root.
        other = self.repo.parent / "other"
        subprocess.run(["git", "init", "-q", "--template=", str(other)], check=True, capture_output=True)
        self.helper("started", other)
        self.assert_refused()

    def test_start_must_be_recent_and_newer_than_completion(self):
        for started in (self.now - 86401, self.old, self.now + 1):
            with self.subTest(started=started):
                audit.note_attempt(str(self.repo), started, "started")
                self.assertFalse(audit.complete(str(self.repo), self.now))
                self.assertEqual(self.tsv.read_bytes(), self.before)
        # Equality to the last completion also refuses an otherwise fresh start.
        self.tsv.write_text(f"{self.repo}\t{self.now - 1}\t0\n", encoding="utf-8")
        audit.note_attempt(str(self.repo), self.now - 1, "started")
        self.assert_refused()
        self.helper("started")
        self.assertEqual(self.helper("complete").stdout, "Whole-project audit recorded.\n")
        self.assert_attempt("completed")

    def test_corrupt_attempts_are_quarantined(self):
        quarantine = self.attempts.with_suffix(".json.corrupt")
        for invalid in (b"{broken", b"[]", b"\xff"):
            with self.subTest(invalid=invalid):
                self.attempts.write_bytes(invalid)
                self.helper("started")
                self.assertEqual(quarantine.read_bytes(), invalid)
                self.assert_attempt("started")
                self.assertEqual(self.tsv.read_bytes(), self.before)

    def test_rendered_outcome_block_falls_back_to_python_without_claude_env(self):
        command = (PLUGIN / "commands" / "state-machines.md").read_text(encoding="utf-8")
        self.assertIn("skill's audit outcome step", command)
        skill_dir = PLUGIN / "skills" / "implicit-state-machines"
        skill = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("${CLAUDE_SKILL_DIR}/../../scripts/state_audit.py", skill)
        match = re.search(r"```bash\n(helper=.*?)\n```", skill, re.S)
        self.assertIsNotNone(match, "expected a Bash block with literal path placeholders")
        block = match.group(1)
        helper = (skill_dir / "../../scripts/state_audit.py").resolve()
        rendered = block.replace("'/absolute/plugin/path/scripts/state_audit.py'", shlex.quote(helper.as_posix()))
        rendered = rendered.replace("'/absolute/root/of/audited/repo'", shlex.quote(self.repo.as_posix()))
        stubs = 'python3() { return 1; }\n'
        stubs += f'python() {{ {shlex.quote(Path(sys.executable).as_posix())} "$@"; }}\n'
        env = dict(os.environ)
        env.pop("CLAUDE_PLUGIN_ROOT", None)
        env.pop("CLAUDE_PROJECT_DIR", None)
        self.helper("started")
        result = subprocess.run([BASH, "-c", stubs + rendered], env=env, cwd=self.repo.parent,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "Whole-project audit recorded.\n")
        self.assert_attempt("completed")

    def test_skill_loaded_then_aborted(self):
        self.load_skill("craftsman:commit-craft")
        self.assertFalse(self.attempts.exists())
        self.load_skill()
        self.assertEqual(self.tsv.read_bytes(), self.before)
        self.assert_attempt("started")
        self.assertIn("31 days ago", audit.due(str(self.repo), self.now))

    def test_skill_focus_is_partial_before_the_audit(self):
        self.load_skill(args=" \t ")
        self.assert_attempt("started")
        self.load_skill(args="orders\nand payments")
        self.assert_attempt("partial")
        self.assert_refused()
        self.assertEqual(self.tsv.read_bytes(), self.before)

    def test_noncompletion_outcomes_keep_freshness_on_repeated_runs(self):
        for status in ("partial", "failed", "cancelled", "partial"):
            self.load_skill()
            self.helper(status)
            self.assertEqual(self.tsv.read_bytes(), self.before, status)
            self.assert_attempt(status)
            self.assert_refused()
        self.assertIn("31 days ago", audit.due(str(self.repo), self.now))
        self.helper("started")
        self.assertEqual(self.helper("complete").stdout, "Whole-project audit recorded.\n")
        self.assert_attempt("completed")

    def test_full_completion_and_reminder_timing(self):
        self.assertIsNone(audit.due(str(self.repo), self.old + 30 * audit.DAY - 1))
        first = self.old + 30 * audit.DAY
        self.assertIn("30 days ago", audit.due(str(self.repo), first))
        self.assertIsNone(audit.due(str(self.repo), first + audit.NUDGE_EVERY - 1))
        self.assertIn("37 days ago", audit.due(str(self.repo), first + audit.NUDGE_EVERY))
        self.tsv.write_bytes(self.before)
        self.load_skill()
        self.assertEqual(self.helper("complete").stdout, "Whole-project audit recorded.\n")
        self.assert_attempt("completed")
        self.assert_refused()
        project, other = self.tsv.read_text(encoding="utf-8").splitlines()
        root, audited, nudged = project.split("\t")
        self.assertEqual((root, nudged, other), (str(self.repo), "0", "/other\t5\t6"))
        audited = int(audited)
        self.assertGreaterEqual(audited, self.now)
        self.load_skill()
        self.helper("partial")
        self.assertIsNone(audit.due(str(self.repo), audited + 30 * audit.DAY - 1))
        self.assertIn("30 days ago", audit.due(str(self.repo), audited + 30 * audit.DAY))

    def test_legacy_record_command_cannot_mark_completion(self):
        self.helper("record")
        self.assertEqual(self.tsv.read_bytes(), self.before)

    def test_disabled_reminders_leave_existing_tsv_alone(self):
        with patch.dict(os.environ, CRAFTSMAN_STATE_AUDIT_DAYS="0"):
            self.assertEqual(self.helper("due").stdout, "")
        self.assertEqual(self.tsv.read_bytes(), self.before)

    def test_old_writer_leaves_new_state_and_three_column_rows(self):
        self.load_skill()
        self.helper("partial")
        self.assertEqual(self.tsv.read_bytes(), self.before)
        self.assert_attempt("partial")
        before_attempts = self.attempts.read_bytes()

        # 0.14.0 reads exactly three columns and atomically replaces the whole TSV.
        rows = {}
        for line in self.tsv.read_text(encoding="utf-8").splitlines():
            cols = line.split("\t")
            if len(cols) == 3:
                try:
                    rows[cols[0]] = (int(cols[1]), int(cols[2]))
                except ValueError:
                    pass
        rows["/other"] = (7, 6)
        replacement = self.tsv.with_suffix(".tmp")
        replacement.write_text(
            "".join(f"{root}\t{audited}\t{nudged}\n" for root, (audited, nudged) in sorted(rows.items())),
            encoding="utf-8",
        )
        replacement.replace(self.tsv)
        self.assertEqual(self.attempts.read_bytes(), before_attempts)
        self.assertEqual(rows[str(self.repo)], (self.old, 0))
        self.assertIn("31 days ago", audit.due(str(self.repo), self.now))


if __name__ == "__main__":
    unittest.main(verbosity=2)
