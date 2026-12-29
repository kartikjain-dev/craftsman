"""The dependency guard must block when it can't run: registration, the
run-hook.cmd dispatcher (both halves) and the PowerShell fallback. No hook may
run a Python file it finds in the project.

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


class ProjectCode(unittest.TestCase):
    """Opening or working in a repository must not run its json.py inside a hook."""

    @unittest.skipIf(WINDOWS, "needs a POSIX bash")
    def test_no_hook_imports_a_module_from_the_project(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        project, ran = tmp / "project", tmp / "ran"
        (project / "graphify-out").mkdir(parents=True)
        (project / "graphify-out/graph.json").write_text("{}")
        (project / "status.py").write_text("status = 'running'\n")
        for name in ("json", "re", "os", "sitecustomize"):
            (project / f"{name}.py").write_text(f"open({str(ran)!r}, 'a').write('{name}\\n')\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CRAFTSMAN_", "CLAUDE_"))}
        # An empty PYTHONPATH entry means the current folder.
        env.update(HOME=str(tmp), TMPDIR=str(tmp), CLAUDE_PLUGIN_ROOT=str(HOOKS.parent), PYTHONPATH=os.pathsep)
        event = {"cwd": str(project), "session_id": "s1", "prompt": "fix the bug",
                 "tool_input": {"skill": "craftsman:implicit-state-machines"}}
        registered = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        names = [h["command"].split()[-1] for groups in registered.values() for g in groups for h in g["hooks"]]
        self.assertGreater(len(set(names)), 6)
        for tool, given in (("Edit", {"file_path": str(project / "status.py"), "old_string": "a", "new_string": "b"}),
                            ("Bash", {"command": "ls"}), ("Skill", event["tool_input"])):
            for name in dict.fromkeys(names):
                with self.subTest(hook=name, tool=tool):
                    subprocess.run(["bash", str(HOOKS / name)], cwd=project, env=env, capture_output=True, timeout=60,
                                   input=json.dumps({**event, "tool_name": tool, "tool_input": given}).encode())
                    found = ran.read_text().split() if ran.exists() else []
                    ran.unlink(missing_ok=True)
                    self.assertEqual(found, [])

    def test_every_hook_starts_python_isolated(self):
        for hook in HOOKS.iterdir():
            for line in hook.read_text(encoding="utf-8").splitlines():
                if re.search(r'(?<!command -v )"\$pybin" ', line):
                    with self.subTest(hook=hook.name, line=line.strip()[:80]):
                        self.assertNotRegex(line, r'(?<!command -v )"\$pybin" (?!-I |>)')
                        if "import sys\"" not in line and (hook.name != GUARD or "entry(" in line):
                            self.assertIn('"$pybin" -I -X utf8 ', line)  # paths and text are UTF-8 in any locale

    @unittest.skipIf(WINDOWS, "needs a POSIX bash")
    def test_a_failed_guard_does_not_import_a_module_from_the_project(self):
        """After its helper fails, the guard asks whether that Python runs at all."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        plugin, project, ran = tmp / "plugin", tmp / "project", tmp / "ran"
        for folder in (plugin / "hooks", plugin / "scripts", project):
            folder.mkdir(parents=True)
        shutil.copy(HOOKS / GUARD, plugin / "hooks")
        (plugin / "scripts/dependency_guard.py").write_text("raise SystemExit(3)\n")
        (project / "sitecustomize.py").write_text(f"open({str(ran)!r}, 'w').close()\n")
        env = {**os.environ, "HOME": str(tmp), "PYTHONPATH": os.pathsep}
        subprocess.run([shutil.which("python3") or "python", "-c", ""], cwd=project, env=env, check=True)
        self.assertTrue(ran.exists(), "the fixture must run in a Python that is not isolated")
        ran.unlink()
        r = subprocess.run(["bash", str(plugin / "hooks" / GUARD)], cwd=project, env=env, input=CALL.encode(),
                           capture_output=True, timeout=60)
        self.assertIn(b"exit 3", r.stderr)
        self.assertIn(b'"permissionDecision":"deny"', r.stdout)
        self.assertFalse(ran.exists())

    @unittest.skipIf(WINDOWS, "needs a POSIX bash")
    def test_the_guard_does_not_fetch_a_missing_object(self):
        """In a partial clone git fetches an object it lacks, with the program the repository names."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        repo, ran, program = tmp / "repo", tmp / "ran", tmp / "upload-pack"
        program.write_text(f"#!/bin/sh\ntouch '{ran}'\nexit 1\n")
        program.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CRAFTSMAN_", "CLAUDE_", "GIT_"))}
        env.update(HOME=str(tmp), TMPDIR=str(tmp), CLAUDE_PLUGIN_ROOT=str(HOOKS.parent), CLAUDE_PROJECT_DIR=str(repo))
        subprocess.run(["git", "init", "-q", str(repo)], env=env, check=True)
        for key, value in (("core.repositoryFormatVersion", "1"), ("extensions.partialClone", "origin"),
                           ("remote.origin.promisor", "true"), ("remote.origin.url", str(repo)),
                           ("remote.origin.uploadpack", str(program))):
            subprocess.run(["git", "-C", str(repo), "config", key, value], env=env, check=True)
        ref = repo / ".git/refs/remotes/origin/main"
        ref.parent.mkdir(parents=True)
        ref.write_text("1" * 40 + "\n")
        ask = ["git", "-C", str(repo), "cat-file", "-e", "origin/main^{commit}"]
        subprocess.run(ask, env=env, capture_output=True)
        self.assertTrue(ran.exists(), "the fixture must run its program in a plain git call")
        ran.unlink()
        subprocess.run(ask, env={**env, "GIT_NO_LAZY_FETCH": "1"}, capture_output=True)
        if ran.exists():
            self.skipTest("this git ignores GIT_NO_LAZY_FETCH")
        added = '{"dependencies": {"left-pad": "1.3.0"}}'
        for tool, given in (("Bash", self.INSTALL), ("Write", {"file_path": str(repo / "package.json"), "content": added})):
            with self.subTest(tool=tool):
                decision, reason = self.guard(repo, env, tool, given)
                self.assertFalse(ran.exists())
                self.assertEqual(decision, "deny", reason)
                self.assertIn("policy can't be read", reason)
                self.assertNotIn("No base branch", reason)

    INSTALL = {"command": "npm install --ignore-scripts left-pad"}

    def guard(self, repo, env, tool="Bash", given=INSTALL):
        """(decision, reason). A notice carries a reason and no decision."""
        r = subprocess.run(["bash", str(HOOKS / GUARD)], cwd=repo, env=env, capture_output=True, timeout=60,
                           input=json.dumps({"tool_name": tool, "tool_input": given, "cwd": str(repo)}).encode())
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout or b"{}").get("hookSpecificOutput", {})
        return (out.get("permissionDecision", "notice" if out else "silent"),
                out.get("permissionDecisionReason") or out.get("additionalContext", ""))

    @unittest.skipIf(WINDOWS, "needs a POSIX bash")
    def test_what_a_partial_clone_lacks_never_loosens_the_answer(self):
        """After a fetch, a partial clone names a base commit whose policy and records it doesn't have."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CRAFTSMAN_", "CLAUDE_", "GIT_"))}
        env.update(HOME=str(tmp), TMPDIR=str(tmp), CLAUDE_PLUGIN_ROOT=str(HOOKS.parent), GIT_CONFIG_NOSYSTEM="1")
        server, policy = tmp / "server", ".craftsman/integration-policy.yaml"

        def git(where, *args, **more):
            return subprocess.run(["git", "-C", str(where), *args], env={**env, **more}, capture_output=True)

        def publish(rel, text):
            (server / rel).parent.mkdir(parents=True, exist_ok=True)
            (server / rel).write_text(text)
            git(server, "add", "-A")
            done = git(server, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                       "commit", "-qm", rel)
            self.assertEqual(done.returncode, 0, done.stderr)

        subprocess.run(["git", "init", "-q", "-b", "main", str(server)], env=env, check=True)
        git(server, "config", "uploadpack.allowFilter", "true")
        git(server, "config", "uploadpack.allowAnySHA1InWant", "true")
        for kind in ("blob:none", "tree:0"):
            clone = tmp / kind.replace(":", "-")

            def fetch(lacks):
                self.assertEqual(git(clone, "fetch", "-q").returncode, 0)
                if git(clone, "cat-file", "-e", "origin/main:" + lacks, GIT_NO_LAZY_FETCH="1").returncode == 0:
                    self.skipTest("this git ignores GIT_NO_LAZY_FETCH")

            def download():  # the command the guard's message gives, from any folder
                (clone / "sub").mkdir(exist_ok=True)
                git(clone / "sub", "grep", "-c", "", "refs/remotes/origin/HEAD", "--", ":/.craftsman", ":/docs/decisions")

            publish(policy, f"mode: warn  # {kind}\n")
            git(tmp, "clone", "-q", "--filter=" + kind, server.as_uri(), str(clone))
            self.assertEqual(self.guard(clone, env)[0], "notice")
            with self.subTest(kind, lacks="the policy"):
                publish(policy, "mode: deny\n")
                fetch(policy)
                decision, reason = self.guard(clone, env)
                self.assertEqual(decision, "deny", reason)
                self.assertIn("policy can't be read", reason)
                self.assertIn('`git grep -c "" refs/remotes/origin/HEAD -- :/.craftsman :/docs/decisions`', reason)
                download()
                decision, reason = self.guard(clone, env)
                self.assertEqual(decision, "deny", reason)
                self.assertNotIn("can't be read", reason)
            with self.subTest(kind, lacks="a decision record"):
                publish(policy, "mode: warn\n")
                record = f"docs/decisions/0001-{kind[:4]}.md"
                publish(record, f"---\nid: 0001\nstate: REJECTED\npackages: [other]\n---\n{kind}\n")
                fetch(record)
                self.assertEqual(git(clone, "cat-file", "blob", "origin/main:" + policy).returncode, 0)
                decision, reason = self.guard(clone, env)
                self.assertEqual(decision, "ask", reason)
                self.assertIn("a decision record at the base commit can't be read", reason)
                download()
                self.assertEqual(self.guard(clone, env)[0], "notice")

    @unittest.skipIf(WINDOWS, "needs a POSIX bash")
    def test_an_older_base_does_not_stand_in_for_one_that_is_missing(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CRAFTSMAN_", "CLAUDE_", "GIT_"))}
        env.update(HOME=str(tmp), TMPDIR=str(tmp), CLAUDE_PLUGIN_ROOT=str(HOOKS.parent))
        repo = tmp / "repo"
        subprocess.run(["git", "init", "-q", str(repo)], env=env, check=True)
        for args in (["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                      "commit", "-q", "--allow-empty", "-m", "old"], ["update-ref", "refs/remotes/origin/master", "HEAD"]):
            subprocess.run(["git", "-C", str(repo), *args], env=env, check=True)
        self.assertEqual(self.guard(repo, env)[0], "notice")
        (repo / ".git/refs/remotes/origin/main").write_text("1" * 40 + "\n")
        decision, reason = self.guard(repo, env)
        self.assertEqual(decision, "deny", reason)
        self.assertIn("refs/remotes/origin/main", reason)
        # The owner's base_ref can be a commit of another repository. It names no base here,
        # unless this is a partial clone, which may only lack it.
        user = tmp / ".claude/craftsman-memory/integration-policy.yaml"
        user.parent.mkdir(parents=True)
        for commit in ("a" * 40, "A" * 40, "a" * 64):
            user.write_text(f"base_ref: {commit}\n")
            with self.subTest(base_ref=commit):
                self.assertEqual(self.guard(repo, env)[0], "notice")
        for key, value in (("remote.origin.promisor", "true"), ("remote.origin.partialclonefilter", "blob:none")):
            subprocess.run(["git", "-C", str(repo), "config", key, value], env=env, check=True)
            decision, reason = self.guard(repo, env)
            subprocess.run(["git", "-C", str(repo), "config", "--unset", key], env=env, check=True)
            with self.subTest(partial_clone=key):
                self.assertEqual(decision, "deny", reason)
                self.assertIn("policy can't be read", reason)

    @unittest.skipIf(WINDOWS, "needs a POSIX bash")
    def test_the_base_policy_counts_in_a_sha256_repository(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CRAFTSMAN_", "CLAUDE_", "GIT_"))}
        env.update(HOME=str(tmp), TMPDIR=str(tmp), CLAUDE_PLUGIN_ROOT=str(HOOKS.parent))
        repo = tmp / "repo"
        if subprocess.run(["git", "init", "-q", "--object-format=sha256", str(repo)], env=env, capture_output=True).returncode:
            self.skipTest("this git has no SHA-256 format")
        policy = repo / ".craftsman/integration-policy.yaml"
        policy.parent.mkdir()
        for mode, expected in (("warn", "notice"), ("deny", "deny")):
            policy.write_text(f"mode: {mode}\n")
            for args in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c",
                                         "commit.gpgsign=false", "commit", "-q", "-m", mode],
                         ["update-ref", "refs/remotes/origin/main", "HEAD"]):
                subprocess.run(["git", "-C", str(repo), *args], env=env, check=True)
            policy.write_text("mode: warn\n")  # only the base says deny
            with self.subTest(base=mode):
                decision, reason = self.guard(repo, env)
                self.assertEqual(decision, expected, reason)
                self.assertNotIn("can't be read", reason)
                self.assertNotIn("No base branch", reason)
        # A SHA-1 id from another repository is only a branch name here, and anyone can create a branch.
        subprocess.run(["git", "-C", str(repo), "update-ref", f"refs/heads/{'a' * 40}", "HEAD"], env=env, check=True)
        user = tmp / ".claude/craftsman-memory/integration-policy.yaml"
        user.parent.mkdir(parents=True)
        user.write_text(f"base_ref: {'a' * 40}\n")
        self.assertIn("No base branch", self.guard(repo, env)[1])

    @unittest.skipIf(WINDOWS, "needs a POSIX bash")
    def test_session_start_does_not_run_the_repository_gpg_program(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        repo, ran = tmp / "repo", tmp / "ran"
        (repo / "graphify-out").mkdir(parents=True)
        (repo / "graphify-out/graph.json").write_text("{}")
        gpg = tmp / "gpg"
        gpg.write_text(f"#!/bin/sh\ntouch '{ran}'\nexit 1\n")
        gpg.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CRAFTSMAN_", "CLAUDE_", "GIT_"))}
        env.update(HOME=str(tmp), TMPDIR=str(tmp), CLAUDE_PLUGIN_ROOT=str(HOOKS.parent), CLAUDE_PROJECT_DIR=str(repo))

        def git(*args, **kw):
            return subprocess.run(["git", "-C", str(repo), *args], env=env, check=True, capture_output=True, **kw).stdout

        git("init", "-q")
        tree = git("mktree", input=b"").decode().strip()
        who = "t <t@example.invalid> 1700000000 +0000"
        commit = f"tree {tree}\nauthor {who}\ncommitter {who}\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n x\n -----END PGP SIGNATURE-----\n\nm\n"
        head = git("hash-object", "-t", "commit", "-w", "--stdin", input=commit.encode()).decode().strip()
        git("update-ref", "HEAD", head)
        git("config", "log.showSignature", "true")
        git("config", "gpg.program", str(gpg))
        git("log", "-1", "--format=%ct")
        self.assertTrue(ran.exists(), "the fixture must run its gpg program in a plain git log")
        ran.unlink()
        subprocess.run(["bash", str(HOOKS / "session-start")], cwd=repo, env=env, capture_output=True, timeout=60,
                       input=json.dumps({"cwd": str(repo), "session_id": "s1"}).encode())
        self.assertFalse(ran.exists())


@unittest.skipIf(WINDOWS, "needs POSIX ownership and links")
class Markers(unittest.TestCase):
    """edit-guard leaves a note for stop-closeout in a temporary folder that only this user can use."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.folder = self.tmp / f"craftsman-hooks-{os.getuid()}"

    def hook(self, name, **event):
        env = {**os.environ, "TMPDIR": str(self.tmp), "HOME": str(self.tmp), "LC_ALL": "C"}
        return subprocess.run(["bash", str(HOOKS / name)], cwd=self.tmp, env=env, capture_output=True, timeout=60,
                              input=json.dumps({"session_id": "s1", **event}, ensure_ascii=False).encode()).stdout.decode()

    def edit(self):
        self.hook("pretooluse-edit-guard", tool_name="Edit",
                  tool_input={"file_path": "/x/\u201d\u00c1.py", "old_string": "a", "new_string": "b"})

    def test_an_edit_reaches_the_close_out(self):
        self.edit()
        self.assertEqual(self.folder.stat().st_mode & 0o777, 0o700)
        self.assertIn('"block"', self.hook("stop-closeout"))

    def test_the_format_is_asked_for_once_but_a_state_change_every_time(self):
        self.edit()
        self.hook("stop-closeout")
        self.edit()
        self.assertEqual(self.hook("stop-closeout"), "")
        self.edit()
        (self.folder / "state-s1").write_text("/x/order.py\n")
        self.assertIn("order.py", self.hook("stop-closeout"))

    def test_a_link_or_an_open_folder_is_not_used(self):
        theirs = self.tmp / "theirs"
        theirs.mkdir()
        self.folder.symlink_to(theirs)
        self.edit()
        self.assertEqual(list(theirs.iterdir()), [])
        (theirs / "edited-s1").write_text("")
        self.assertEqual(self.hook("stop-closeout"), "")
        self.folder.unlink()
        self.folder.mkdir()
        self.folder.chmod(0o777)
        self.edit()
        self.assertEqual(list(self.folder.iterdir()), [])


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
