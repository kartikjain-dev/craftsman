"""The opt-in trim of long Bash output: off by default, head, tail and a full
copy when on, and the result left alone whenever anything is off. Stdlib only.
"""
import json
import os
import shutil
import subprocess
import tempfile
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
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("CRAFTSMAN_", "CLAUDE_"))}
        self.env.update(HOME=str(self.tmp), TMPDIR=str(self.tmp), TEMP=str(self.tmp), TMP=str(self.tmp),
                        CRAFTSMAN_TRIM_OUTPUT="on")

    def run_hook(self, payload, cwd=None):
        done = subprocess.run([BASH, str(HOOKS / "posttooluse-trim-output")], cwd=cwd or self.tmp, env=self.env,
                              input=payload, capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.decode()

    def hook(self, stdout=LONG, stderr="", command="make test", tool="Bash", **result):
        response = {"stdout": stdout, "stderr": stderr, "interrupted": False, "isImage": False, **result}
        out = self.run_hook(json.dumps({"tool_name": tool, "tool_input": {"command": command},
                                        "tool_response": response}).encode())
        return json.loads(out)["hookSpecificOutput"]["updatedToolOutput"] if out else None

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
        self.assertIsNone(self.hook(stdout=numbered(4000)))

    def test_images_interrupted_commands_and_other_tools_are_left_alone(self):
        self.assertIsNone(self.hook(isImage=True))
        self.assertIsNone(self.hook(interrupted=True))
        self.assertIsNone(self.hook(tool="Read"))

    def test_reading_a_saved_copy_gives_it_whole(self):
        self.hook()
        self.assertIsNone(self.hook(command=f"cat '{self.copies()[0]}'"))

    def test_input_it_cannot_read_changes_nothing(self):
        for payload in (b"", b"not json", b"[]", b'{"tool_name": "Bash"}',
                        b'{"tool_name": "Bash", "tool_response": "text"}',
                        b'{"tool_name": "Bash", "tool_input": "x", "tool_response": {"stdout": 1}}'):
            with self.subTest(payload=payload):
                self.assertEqual(self.run_hook(payload), "")

    @unittest.skipIf(WINDOWS, "needs POSIX ownership and links")
    def test_a_folder_it_cannot_trust_means_no_trim(self):
        folder = self.tmp / f"craftsman-trim-{os.getuid()}"
        folder.mkdir()
        folder.chmod(0o755)
        self.assertIsNone(self.hook())
        folder.rmdir()
        (self.tmp / "elsewhere").mkdir(mode=0o700)
        folder.symlink_to(self.tmp / "elsewhere")
        self.assertIsNone(self.hook())
        self.assertEqual(list((self.tmp / "elsewhere").iterdir()), [])

    @unittest.skipIf(WINDOWS, "needs a POSIX bash")
    def test_a_module_in_the_project_is_not_imported(self):
        for name in ("json", "tempfile", "sitecustomize"):
            (self.tmp / f"{name}.py").write_text(f"open({str(self.tmp / 'ran')!r}, 'a').write('{name}')\n")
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
