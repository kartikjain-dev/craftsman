"""The dependency guard must block when it can't run: registration, the
run-hook.cmd dispatcher (both halves) and the PowerShell fallback.

The cmd.exe and PowerShell cases run only on Windows (CI has a Windows job);
elsewhere they are reported as skipped. Stdlib only.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[2] / "craftsman-plugin" / "hooks"
GUARD = "pretooluse-dependency-guard"
WINDOWS = os.name == "nt"
CALL = json.dumps({"tool_name": "Bash", "tool_input": {"command": "npx -y evil-pkg"}, "cwd": tempfile.gettempdir()})


class Registration(unittest.TestCase):
    def setUp(self):
        groups = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
        self.entries = [(g["matcher"], h) for g in groups for h in g["hooks"] if GUARD in h["command"]]

    def test_every_tool_that_can_install_or_edit_is_matched(self):
        tools = {t for matcher, _ in self.entries for t in matcher.split("|")}
        self.assertLessEqual({"Bash", "PowerShell", "Edit", "Write", "MultiEdit"}, tools)

    def test_a_hook_that_cannot_start_or_times_out_blocks(self):
        self.assertTrue(self.entries)
        for _, hook in self.entries:
            self.assertEqual(hook.get("onFailure"), "block")


    def test_the_guard_answers_before_claude_code_gives_up(self):
        script = (HOOKS / GUARD).read_text(encoding="utf-8")
        deadline = int(re.search(r"^DEADLINE=(\d+)$", script, re.M).group(1))
        for _, hook in self.entries:
            self.assertLessEqual(deadline + 10, hook["timeout"])


class Dispatcher(unittest.TestCase):
    """A copy of hooks/ whose guard script is missing, broken or fine."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.hooks = self.tmp / "hooks"
        self.hooks.mkdir()
        shutil.copy(HOOKS / "run-hook.cmd", self.hooks)

    def script(self, name, body):
        (self.hooks / name).write_bytes(("#!/usr/bin/env bash\n" + body + "\n").encode())

    def run_hook(self, name, env=None, cwd=None):
        path = str(self.hooks / "run-hook.cmd")
        if WINDOWS:
            cmd = os.path.join(os.environ["SystemRoot"], "System32", "cmd.exe")
            args = '"%s" /d /s /c ""%s" %s"' % (cmd, path, name)
        else:
            args = ["bash", path, name]
        return subprocess.run(args, input=CALL, capture_output=True, text=True, env=env, cwd=cwd, timeout=60)

    def test_missing_guard_script_blocks(self):
        r = self.run_hook(GUARD)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("blocked", r.stderr)

    def test_failing_guard_script_blocks(self):
        for code in (1, 3, 126, 127):
            self.script(GUARD, "exit %d" % code)
            r = self.run_hook(GUARD)
            self.assertEqual(r.returncode, 2, "exit %d gave %d: %s" % (code, r.returncode, r.stderr))

    def test_working_guard_output_and_stdin_pass_through(self):
        self.script(GUARD, "cat")
        r = self.run_hook(GUARD)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, CALL), r.stderr)

    def test_advisory_hooks_never_block(self):
        self.script("session-start", "exit 1")
        self.assertNotEqual(self.run_hook("session-start").returncode, 2)

    # -- Windows only ---------------------------------------------------------

    def without_git_bash(self, path_dir):
        """run-hook.cmd with its two fixed Git paths pointed nowhere and a PATH
        that holds only where.exe (the runner has Git and a WSL bash stub)."""
        f = self.hooks / "run-hook.cmd"
        text = f.read_bytes()
        changed = text.replace(b"\\Git\\bin\\bash.exe", b"\\NoGitHere\\bin\\bash.exe")
        self.assertNotEqual(text, changed)
        f.write_bytes(changed)
        path_dir.mkdir()
        where = os.path.join(os.environ["SystemRoot"], "System32", "where.exe")
        shutil.copy(where, path_dir / "where.exe")
        return dict(os.environ, PATH=str(path_dir)), where

    @unittest.skipUnless(WINDOWS, "needs cmd.exe")
    def test_windows_no_bash_blocks_the_guard_only(self):
        env, _ = self.without_git_bash(self.tmp / "bin")
        r = self.run_hook(GUARD, env)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("no bash found", r.stderr)
        self.assertEqual(self.run_hook("session-start", env).returncode, 0)

    @unittest.skipUnless(WINDOWS, "needs cmd.exe")
    def test_windows_bash_that_cannot_run_the_script_blocks(self):
        # Like the WSL stub in System32: a bash.exe on PATH that only fails.
        env, where = self.without_git_bash(self.tmp / "bin")
        shutil.copy(where, self.tmp / "bin" / "bash.exe")
        self.script(GUARD, "exit 0")
        r = self.run_hook(GUARD, env)
        self.assertEqual(r.returncode, 2, r.stderr)

    @unittest.skipUnless(WINDOWS, "needs cmd.exe")
    def test_windows_bash_in_the_project_folder_is_never_run(self):
        env, where = self.without_git_bash(self.tmp / "bin")
        project = self.tmp / "project"
        project.mkdir()
        shutil.copy(where, project / "bash.exe")
        r = self.run_hook(GUARD, env, cwd=project)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("no bash found", r.stderr)

    @unittest.skipUnless(WINDOWS, "needs cmd.exe")
    def test_windows_real_guard_denies_a_runner(self):
        self.hooks = HOOKS
        r = self.run_hook(GUARD)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    @unittest.skipUnless(WINDOWS, "needs PowerShell")
    def test_windows_powershell_fallback_fails_so_on_failure_decides(self):
        # Without Git Bash, Claude Code hands the hook command to PowerShell,
        # which can't start a quoted path with arguments. It must be a failure
        # (never a silent 0), because onFailure: block acts on failures only.
        self.script(GUARD, "exit 0")
        line = '"%s" %s' % (self.hooks / "run-hook.cmd", GUARD)
        r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", line.replace('"', '\\"')],
                           input=CALL, capture_output=True, text=True, timeout=120)
        self.assertNotEqual(r.returncode, 0, r.stdout)


if __name__ == "__main__":
    unittest.main()
