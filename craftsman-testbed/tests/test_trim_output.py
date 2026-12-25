"""The opt-in trim of long Bash output: off by default, head, tail and a full
copy when on, and the result left alone whenever anything is off. Stdlib only.
"""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[2] / "craftsman-plugin" / "hooks"
BASH = os.environ.get("CRAFTSMAN_TEST_BASH", "bash")
WINDOWS = os.name == "nt"


def numbered(count):
    return "".join(f"line {i}\n" for i in range(count))


LONG = numbered(1500)  # about 14,000 characters


class Trim(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.project = self.tmp / "project"
        self.project.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("CRAFTSMAN_", "CLAUDE_"))}
        self.env.update(HOME=str(self.tmp), TMPDIR=str(self.tmp), TEMP=str(self.tmp), TMP=str(self.tmp),
                        CRAFTSMAN_TRIM_OUTPUT="on")

    def run_hook(self, payload, cwd=None):
        done = subprocess.run([BASH, str(HOOKS / "posttooluse-trim-output")], cwd=cwd or self.project, env=self.env,
                              input=payload, capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.decode()

    def answer(self, stdout=LONG, stderr="", command="make test", tool="Bash", **result):
        response = {"stdout": stdout, "stderr": stderr, "interrupted": False, "isImage": False, **result}
        out = self.run_hook(json.dumps({"tool_name": tool, "tool_input": {"command": command},
                                        "tool_response": response}).encode())
        return json.loads(out)["hookSpecificOutput"] if out else None

    def hook(self, *args, **kwargs):
        answer = self.answer(*args, **kwargs)
        return answer and answer["updatedToolOutput"]

    def folder(self):
        return self.tmp / f"craftsman-trim-{os.getuid() if hasattr(os, 'getuid') else 0}"

    def copies(self):
        return sorted(self.tmp.glob("craftsman-trim-*/bash-*.txt"))

    def test_off_unless_switched_on(self):
        for value in (None, "", "off", "0"):
            with self.subTest(value=value):
                self.env.pop("CRAFTSMAN_TRIM_OUTPUT", None)
                if value is not None:
                    self.env["CRAFTSMAN_TRIM_OUTPUT"] = value
                self.assertIsNone(self.hook())
        self.assertEqual(list(self.tmp.glob("craftsman-trim-*")), [])

    def test_short_output_is_left_alone(self):
        self.assertIsNone(self.hook(stdout=numbered(100)))
        self.assertEqual(self.copies(), [])

    def test_long_output_keeps_head_tail_and_a_full_copy(self):
        new = self.hook(noOutputExpected=False)
        self.assertTrue(new["stdout"].startswith("line 0\nline 1\n"))
        self.assertTrue(new["stdout"].endswith("line 1499\n"))
        self.assertLess(len(new["stdout"]), 8_500)
        self.assertEqual((new["stderr"], new["interrupted"], new["isImage"], new["noOutputExpected"]),
                         ("", False, False, False))
        [copy] = self.copies()
        self.assertIn(str(copy), new["stdout"])
        self.assertEqual(copy.read_text(encoding="utf-8"), LONG)
        log = (copy.parent / "trimmed.log").read_text().split()
        self.assertEqual(len(log), 2)
        self.assertGreater(int(log[1]), 5_000)
        if not WINDOWS:
            self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
            self.assertEqual(copy.parent.stat().st_mode & 0o777, 0o700)

    def test_the_path_also_comes_outside_the_output(self):
        # A command can print a note that looks like the script's own.
        fake = "[craftsman: 9 characters left out here. Copy of this output: /elsewhere/x.txt]\n"
        answer = self.answer(stdout=fake + LONG)
        [copy] = self.copies()
        self.assertIn("/elsewhere/x.txt", answer["updatedToolOutput"]["stdout"])
        self.assertIn(f"The copy is {copy}.", answer["additionalContext"])
        self.assertNotIn("/elsewhere", answer["additionalContext"])

    def test_old_copies_go_at_the_next_trim(self):
        self.hook()
        folder, day = self.folder(), 86_400
        (folder / "bash-dir.txt").mkdir()
        for name, age in (("bash-old.txt", 8), ("bash-recent.txt", 6), ("notes.txt", 30), ("bash-other.log", 30),
                          ("trimmed.log", 30), ("bash-dir.txt", 30)):
            if name not in ("trimmed.log", "bash-dir.txt"):
                (folder / name).write_text(name)
            os.utime(folder / name, (time.time() - age * day,) * 2)
        self.hook(stdout="ok\n")  # nothing to trim, nothing removed
        self.assertTrue((folder / "bash-old.txt").exists())
        self.hook()
        left = {path.name for path in folder.iterdir()}
        self.assertNotIn("bash-old.txt", left)
        self.assertLessEqual({"bash-recent.txt", "notes.txt", "bash-other.log", "trimmed.log", "bash-dir.txt"}, left)
        self.assertEqual(len(left), 7)  # and the copies of the two trims

    def test_long_stderr_is_trimmed_and_kept(self):
        new = self.hook(stdout="ok\n", stderr=LONG)
        self.assertEqual(new["stdout"], "ok\n")
        self.assertIn("characters left out", new["stderr"])
        self.assertEqual(self.copies()[0].read_text(encoding="utf-8"), "ok\n\n--- stderr ---\n" + LONG)

    def test_one_very_long_line_is_still_cut(self):
        new = self.hook(stdout="a" * 12_000 + "b" * 100)
        self.assertLess(len(new["stdout"]), 8_500)
        self.assertTrue(new["stdout"].startswith("aaaa") and new["stdout"].endswith("b" * 100))

    def test_output_claude_code_saves_itself_is_left_alone(self):
        # The shape of a saved output: stdout cut short of 30,000, with the path of the whole.
        self.assertIsNone(self.hook(stdout="x\n" * 14_900, stderr="note\n" * 10,
                                    persistedOutputPath="/somewhere/out.txt", persistedOutputSize=58_736))
        self.assertIsNone(self.hook(persistedOutputPath="/somewhere/out.txt"))  # a lower output limit
        for stdout in ("x\n" * 14_600, numbered(4000)):
            self.assertIsNone(self.hook(stdout=stdout))
        self.assertEqual(self.copies(), [])

    def test_trouble_in_the_part_to_be_cut_leaves_the_output_alone(self):
        half = numbered(700)
        for line in ("FAILED tests/test_x.py::test_y", "TypeError: boom", "error: no", "NullPointerException at A",
                     "3 warnings", "rm: x: Permission denied", "bash: foo: command not found", "not ok 4",
                     "\u2717 renders", "request timed out", "BLOCKED by a guard",
                     "\x1b[31mFAILED\x1b[0m tests/a.py", "\x1b[33mWARNING\x1b[0m x", "\u2715 renders",
                     "  \u00d7 renders", "thread 'main' panicked at src/main.rs:2:5:", "Segmentation fault (core dumped)",
                     "npm ERR! code E404", "cp: /x: No space left on device", "rm: /x: Operation not permitted",
                     "building\x1b[2K\x1b[1GFAILED step", "PASS\x1b[0m\x1b[31mFAIL\x1b[0m x",
                     "a.ts\x1b[31merror\x1b[0mTS1", "\x1b[31mfail\x1b[0med", "\x1b(B\x1b[mfailed",
                     "Merge conflicts in a",
                     "found 3 vulnerabilities", "Severity: HIGH", "gpg: BAD signature from x", "checksum mismatch",
                     "401 Unauthorized", "403 Forbidden", "invalid option", "connect timeout", "2 suites errored",
                     '"errorCount": 2', "ERROR_ACCESS_DENIED", "test_failed", "exited with code 1", "exit status 2",
                     "exit code: 137", '"exitCode": 1,', "ERR_PNPM_OUTDATED_LOCKFILE", "worker_killed",
                     "\x1b[31mkilled\x1b[0m", "Process exited with status 127",
                     "Illegal instruction (core dumped)", "Out of memory", "OOMKilled", "Terminated: 15",
                     "app crashed", "signal: SIGSEGV", "leaks found: 3", "CVE-2026-0001 HIGH xz",
                     "3 high severity issues", "Secret detected in a.txt", "returned non-zero", "rc=2",
                     "fai\x1b]8;;http://x\x07led", "fai\x1b]0;x\x1b\\led",
                     "fai\x1bP1$r0m\x1b\\led", "fai\x1b_x\x1b\\led", "fai\x1b7led", "fai\x1b#8led",
                     "rc: 2", "rc 1", "code=1", "code: 137", "returncode=-9", "return code 1", "returned 1",
                     "f returned 1, expected 0", "returns -1", "| HIGH | xz |", "HIGH: 2", "SEVERITY_HIGH",
                     "hashed_secret", "Found 2 secret(s)", "Secret: x", "src/secrets.py", "memory leak",
                     "config/secrets.yml:3: api_key: x", "generic.secrets.security.detected-key", "jwt.secret.key=x",
                     "goleak.go:78: unexpected goroutines", "returned -1073741819 (0xC0000005)",
                     "returned 3221225477", "returned 1 after 3s", "returned 1 instead of 0",
                     "returned 200", "helper returned 203", "returns 209", "returncode=201", "return code: 204",
                     "return_code = 200", '"returnCode": 202', '"exitCode" : 203', "exit status 203", "rc=200",
                     "returned 201 OK", "returned 1 OK"):
            with self.subTest(line=line):
                text = f"{half}{line}\n{half}"
                self.assertIsNone(self.hook(stdout=text))
                self.assertIsNone(self.hook(stdout="ok\n", stderr=text))
        self.assertIsNone(self.hook(stdout=LONG, stderr=f"{half}error\n{half}"))  # one stream is enough
        self.assertEqual(self.copies(), [])

    def test_harmless_lines_do_not_stop_the_trim(self):
        harmless = ("exit code 0", "exited with code 0", "a skilled team", "a tunable limit", "unblocked 3 tasks",
                    "runtime output", "stderr_path=x", "the exits are here", "severity: low", "v1.0.0-rc.1",
                    "rc=0", ":app:uploadCrashlyticsMappingFile", "leakcanary-android", "\x1b]0;a title\x07",
                    "rc: 0", "code=0", "status code: 200", "returned 0", "returned 15 rows", "returned 1,200 rows",
                    "returned 1.5 MB", "return 1", "HIGH: 0", "a high number", "\x1bP1$r0m\x1b\\", "returned 200 rows",
                    "returned 200 OK", "code: 201", "status_code=204", "returncode=0", "returned 1024 bytes", "returned 1 result", "returned 20 ms")
        text = LONG + "\n".join(harmless) + "\n" + numbered(700)
        self.assertIn("characters left out", self.hook(stdout=text)["stdout"])

    def test_a_word_the_cut_splits_is_still_seen(self):
        self.assertIsNone(self.hook(stdout="x" * 3_997 + "error: boom" + "y" * 8_000))
        self.assertIsNone(self.hook(stdout="x" * 8_000 + "error: boom" + "y" * 3_992))  # the tail is 4,000

    def test_trouble_in_a_kept_part_does_not_stop_the_trim(self):
        new = self.hook(stdout="error: at the start\n" + LONG + "1 failed\n")
        self.assertTrue(new["stdout"].startswith("error: at the start\n"))
        self.assertTrue(new["stdout"].endswith("1 failed\n"))
        self.assertIn("characters left out", new["stdout"])

    def test_the_size_limits(self):
        for size, trimmed in ((10_000, False), (10_001, True), (28_999, True), (29_000, False)):
            with self.subTest(size=size):
                self.assertEqual(self.hook(stdout="a" * size) is not None, trimmed)

    def test_a_log_that_cannot_be_written_keeps_the_trim(self):
        self.folder().mkdir(mode=0o700)
        (self.folder() / "trimmed.log").mkdir()
        self.assertIsNotNone(self.hook())

    @unittest.skipIf(WINDOWS, "needs POSIX links and pipes")
    def test_the_log_is_written_only_when_it_is_a_file(self):
        self.folder().mkdir(mode=0o700)
        log, target = self.folder() / "trimmed.log", self.tmp / "target"
        target.write_text("as it was")
        log.symlink_to(target)
        self.assertIsNotNone(self.hook())
        self.assertEqual(target.read_text(), "as it was")
        log.unlink()
        os.mkfifo(log)
        self.assertIsNotNone(self.hook())  # nobody reads the pipe: no wait
        reader = os.open(log, os.O_RDONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, reader)
        self.assertIsNotNone(self.hook())
        self.assertEqual(os.read(reader, 100), b"")

    def test_nothing_to_trim_in_a_long_event(self):
        self.assertIsNone(self.hook(stdout="ok\n", command="echo " + "a" * 20_000))
        self.assertIsNone(self.hook(stdout=numbered(900), stderr=numbered(900)))  # 8,000 or so each
        self.assertEqual(self.copies(), [])

    def test_a_copy_that_cannot_be_saved_means_no_trim(self):
        self.folder().write_text("a file")
        self.assertIsNone(self.hook())

    def test_images_interrupted_commands_and_other_tools_are_left_alone(self):
        self.assertIsNone(self.hook(isImage=True))
        self.assertIsNone(self.hook(interrupted=True))
        self.assertIsNone(self.hook(tool="Read"))

    def test_reading_a_saved_copy_gives_it_whole(self):
        self.hook()
        self.assertIsNone(self.hook(command=f"cat '{self.copies()[0]}'"))

    def test_input_it_cannot_read_changes_nothing(self):
        long = "a" * 12_000  # long enough to get past the shell and into the script
        for payload in ("not json " + long, json.dumps([long]), json.dumps({"tool_name": "Bash", "x": long}),
                        json.dumps({"tool_name": "Bash", "tool_response": long}),
                        json.dumps({"tool_name": "Bash", "tool_input": long,
                                    "tool_response": {"stdout": long, "stderr": ""}}),
                        json.dumps({"tool_name": "Bash", "tool_response": {"stdout": 1, "stderr": long}})):
            with self.subTest(payload=payload[:60]):
                self.assertEqual(self.run_hook(payload.encode()), "")

    @unittest.skipIf(WINDOWS, "needs POSIX ownership and links")
    def test_a_folder_it_cannot_trust_means_no_trim(self):
        folder = self.folder()
        folder.mkdir()
        folder.chmod(0o755)
        self.assertIsNone(self.hook())
        folder.rmdir()
        (self.tmp / "elsewhere").mkdir(mode=0o700)
        folder.symlink_to(self.tmp / "elsewhere")
        self.assertIsNone(self.hook())
        self.assertEqual(list((self.tmp / "elsewhere").iterdir()), [])

    @unittest.skipIf(WINDOWS, "needs a POSIX temporary folder setting")
    def test_the_project_is_never_the_temporary_folder(self):
        event = {"tool_name": "Bash", "tool_response": {"stdout": LONG, "stderr": ""}}
        self.assertEqual(self.run_hook(json.dumps(event).encode(), cwd=self.tmp), "")
        self.assertEqual(list(self.tmp.glob("craftsman-trim-*")), [])

    def test_a_temporary_folder_inside_the_project_means_no_trim(self):
        event = json.dumps({"tool_name": "Bash", "tool_response": {"stdout": LONG, "stderr": ""}}).encode()
        inside, deeper = self.project / "tmp", self.project / "src" / "app"
        inside.mkdir()
        deeper.mkdir(parents=True)
        self.env.update(TMPDIR=str(inside), TEMP=str(inside), TMP=str(inside))
        self.assertEqual(self.run_hook(event), "")  # in the current folder
        self.assertNotEqual(self.run_hook(event, cwd=deeper), "")  # beside it, and no repository around both
        shutil.rmtree(inside / self.folder().name)
        (self.project / ".git").write_text("gitdir: elsewhere\n")  # a file in a worktree
        self.assertEqual(self.run_hook(event, cwd=deeper), "")  # in its repository
        nested = self.project / "vendor" / "sub"  # a submodule or a worktree in the project
        nested.mkdir(parents=True)
        (nested / ".git").write_text("gitdir: elsewhere\n")
        apart = self.tmp / "apart"  # beside the project, in no repository
        apart.mkdir()
        for cwd in (nested, apart):
            self.assertEqual(self.run_hook(event, cwd=cwd), "")
        self.assertEqual(list(inside.iterdir()), [])
        beside = self.tmp / "project-tmp"  # a name that starts the same
        beside.mkdir()
        self.env.update(TMPDIR=str(beside), TEMP=str(beside), TMP=str(beside))
        self.assertNotEqual(self.run_hook(event), "")

    def test_the_project_is_found_in_any_letter_case(self):
        inside = self.project / "tmp"
        inside.mkdir()
        other = self.tmp / "PROJECT" / "TMP"
        if not other.exists():
            self.skipTest("file names are case-sensitive here")
        self.env.update(TMPDIR=str(other), TEMP=str(other), TMP=str(other))
        event = json.dumps({"tool_name": "Bash", "tool_response": {"stdout": LONG, "stderr": ""}}).encode()
        self.assertEqual(self.run_hook(event), "")
        self.assertEqual(list(inside.iterdir()), [])

    @unittest.skipIf(WINDOWS, "needs a POSIX bash")
    def test_a_module_in_the_project_is_not_imported(self):
        for name in ("json", "tempfile", "sitecustomize"):
            (self.project / f"{name}.py").write_text(f"open({str(self.tmp / 'ran')!r}, 'a').write('{name}')\n")
        self.env["PYTHONPATH"] = os.pathsep  # an empty entry means the current folder
        self.assertIsNotNone(self.hook())
        self.assertFalse((self.tmp / "ran").exists())


class Registration(unittest.TestCase):
    def test_it_runs_after_successful_bash_calls_only(self):
        hooks = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        found = [(event, group["matcher"]) for event, groups in hooks.items() for group in groups
                 for h in group["hooks"] if "posttooluse-trim-output" in h["command"]]
        self.assertEqual(found, [("PostToolUse", "Bash")])


if __name__ == "__main__":
    unittest.main()
