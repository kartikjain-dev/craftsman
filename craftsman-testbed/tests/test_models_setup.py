#!/usr/bin/env python3
"""craftsman-models and its session-start note on disposable copies of the plugin, and command frontmatter.
No model, no network.

    python3 craftsman-testbed/tests/test_models_setup.py
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[2] / "craftsman-plugin"
BASH = os.environ.get("CRAFTSMAN_TEST_BASH") or shutil.which("bash") or "/bin/bash"
DEEP, BALANCED = "claude-opus-5-6", "claude-sonnet-5-6"
FORCED = "agents ignore their model field"
NO_MODES = os.name == "nt" or os.geteuid() == 0  # file permissions don't stop this user


def agent_files(root):
    return {p.name: p.read_bytes() for p in sorted((root / "agents").glob("*.md"))}


class PluginCopy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.copy("plugin")

    def copy(self, name):
        root = Path(self.tmp.name) / name
        for part in ("agents", "scripts"):
            shutil.copytree(PLUGIN / part, root / part, ignore=shutil.ignore_patterns("__pycache__"))
        return root

    def run_script(self, *args, root=None, code=0, **env):
        root = root or self.root
        base = {"PATH": os.environ["PATH"], "HOME": self.tmp.name, "CRAFTSMAN_PLUGIN_ROOT": str(root),
                "CRAFTSMAN_CONFIG_DIR": str(Path(self.tmp.name) / "conf")}
        env = {k: v for k, v in dict(base, **env).items() if v is not None}
        r = subprocess.run([BASH, str(root / "scripts/craftsman-models"), *args], env=env, cwd=self.tmp.name,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stdout if code == 0 else r.stdout + r.stderr


class Models(PluginCopy):
    def test_an_exact_pair_changes_only_the_model_and_reset_restores_the_bytes(self):
        shipped = agent_files(self.root)
        self.run_script("set", "claude", "--deep", DEEP, "--balanced", BALANCED)
        want = {b"deep": DEEP.encode(), b"balanced": BALANCED.encode(), b"fast": b"haiku"}
        line = re.compile(rb"^model:.*$", re.M)
        pinned = agent_files(self.root)
        for name, text in pinned.items():
            model, tier = re.search(rb"^model: *(\S+) +# tier: *(\w+)", text, re.M).groups()
            self.assertEqual(model, want[tier], name)
            self.assertEqual(line.sub(b"", text), line.sub(b"", shipped[name]), name)
        update = self.copy("update")
        self.run_script("apply", "--quiet", root=update)
        self.assertEqual(agent_files(update), pinned)
        self.run_script("reset")
        self.assertEqual(agent_files(self.root), shipped)

    def test_show_names_overrides_but_never_their_values(self):
        names = ["CLAUDE_CODE_SUBAGENT_MODEL", "ANTHROPIC_BASE_URL"] + \
                [f"ANTHROPIC_DEFAULT_{m}_MODEL" for m in ("FABLE", "OPUS", "SONNET", "HAIKU")]
        out = self.run_script("show", **{n: "http://user:canary@gateway" for n in names})
        for name in names:
            self.assertIn(name, out)
        self.assertNotIn("canary", out)
        self.assertNotIn("override", self.run_script("show"))

    def test_only_force_1_is_reported_as_forced(self):
        model = {"CLAUDE_CODE_SUBAGENT_MODEL": "canary"}
        self.assertIn(FORCED, self.run_script("show", CLAUDE_CODE_SUBAGENT_MODEL_FORCE="1", **model))
        for value in ("0", ""):
            out = self.run_script("show", CLAUDE_CODE_SUBAGENT_MODEL_FORCE=value, **model)
            self.assertNotIn("FORCE", out)
        self.assertNotIn(FORCED, self.run_script("show", **model))
        self.assertNotIn(FORCED, self.run_script("show", CLAUDE_CODE_SUBAGENT_MODEL_FORCE="1"))
        out = self.run_script("show", CLAUDE_CODE_SUBAGENT_MODEL_FORCE="canary", **model)
        self.assertIn("not 1", out)
        self.assertNotIn("canary", out)
        self.assertNotIn(FORCED, out)

    def test_show_separates_configured_from_observed(self):
        out = self.run_script("show")
        self.assertRegex(out, "Configured in the agent files .*observed in a run can differ")
        self.assertRegex(out, r"reviewer +sonnet +# tier: balanced +effort: medium")

    def test_every_preset_set_can_save_is_accepted_and_any_other_is_refused(self):
        presets = [l.split()[0] for l in self.run_script("list").splitlines()[1:7]]
        self.assertEqual(presets, ["claude", "claude-fable", "inherit", "openai", "gemini", "custom"])
        for preset in presets:
            self.run_script("set", preset)
            self.assertIn(f"Saved profile: {preset} ", self.run_script("show"))
            self.run_script("apply", "--quiet")
            self.run_script("env")
        conf = Path(self.tmp.name) / "conf/models.conf"
        for line in ("preset=CANARY text\n", ""):
            conf.write_text(line + "deep=fable\nbalanced=sonnet\nfast=haiku\n")
            for command in ("apply", "env"):
                out = self.run_script(command, code=1)
                self.assertRegex(out, "missing or unknown preset in .*models.conf")
                self.assertNotIn("CANARY", out)

    def test_a_relative_profile_folder_is_refused_and_nothing_is_touched(self):
        shipped = agent_files(self.root)
        planted = Path(self.tmp.name) / "rel/craftsman/models.conf"
        planted.parent.mkdir(parents=True)
        planted.write_text("preset=claude\ndeep=haiku\nbalanced=haiku\nfast=haiku\n")
        cases = [{"CRAFTSMAN_CONFIG_DIR": "rel/craftsman"}]
        if os.name != "nt":  # Git Bash rewrites HOME; drive and share paths are folder names anywhere else
            cases += [{"CRAFTSMAN_CONFIG_DIR": "", "HOME": "rel"}, {"CRAFTSMAN_CONFIG_DIR": "C:/x"},
                      {"CRAFTSMAN_CONFIG_DIR": "\\\\host\\x"}]
        for env in cases:
            for args in (("show",), ("set", "inherit"), ("apply", "--quiet"), ("reset",), ("env",)):
                with self.subTest(env=env, args=args):
                    self.assertIn("not an absolute path", self.run_script(*args, code=1, **env))
        self.assertEqual(agent_files(self.root), shipped)
        self.assertIn("deep=haiku", planted.read_text())
        self.assertIn("claude", self.run_script("list", CRAFTSMAN_CONFIG_DIR="rel"))

    def test_a_model_name_that_would_break_the_frontmatter_is_refused(self):
        for name in ("foo:", "@foo", "-", "foo:[1m]:"):
            with self.subTest(name):
                self.assertIn("invalid model name", self.run_script("set", "custom", "--deep", name, code=1))
        for name in ("qwen3:32b", "claude-opus-5-6[1m]", "openrouter/anthropic/x@2", "7b", "/models/x", "-x", ".x",
                     "-n", "-e", "-E"):
            with self.subTest(name):
                self.run_script("set", "custom", "--deep", name)
                self.assertIn(f"model: {name} ".encode(), agent_files(self.root)["coder.md"])
                self.run_script("apply", "--quiet")
        conf = Path(self.tmp.name) / "conf/models.conf"
        # Bytes, because text mode writes CRLF on Windows and the preset line is refused first.
        conf.write_bytes(b"preset=custom\ndeep=foo:\nbalanced=sonnet\nfast=haiku\n")
        self.assertIn("invalid deep model", self.run_script("apply", "--quiet", code=1))

    @unittest.skipIf(NO_MODES, "needs file permissions")
    def test_a_failed_rewrite_is_an_error_and_never_reported_as_done(self):
        self.run_script("set", "claude-fable")
        update = self.copy("update")
        for root in (self.root, update):
            self.addCleanup((root / "agents").chmod, 0o755)
            (root / "agents").chmod(0o555)
        for root, *args in ((update, "apply", "--quiet"), (update, "set", "claude-fable"), (self.root, "reset")):
            out = self.run_script(*args, root=root, code=1)
            self.assertRegex(out, "could not rewrite .*agents/coder.md")
            self.assertNotRegex(out, "Re-applied|->|already match|Back to")


class AccountFolder(PluginCopy):
    """Where the pin lives when CLAUDE_CONFIG_DIR is set and CRAFTSMAN_CONFIG_DIR is not."""

    def setUp(self):
        super().setUp()
        self.account = Path(self.tmp.name) / "account"
        self.own = self.account / "craftsman/models.conf"
        self.home_pin = Path(self.tmp.name) / ".claude/craftsman/models.conf"

    def run_account(self, *args, **env):
        return self.run_script(*args, **{"CRAFTSMAN_CONFIG_DIR": "", "CLAUDE_CONFIG_DIR": str(self.account), **env})

    def pin_home(self):
        self.run_account("set", "claude-fable", CLAUDE_CONFIG_DIR="")
        return self.home_pin.read_bytes()

    def test_the_pin_follows_the_account_and_the_explicit_folder_wins(self):
        self.run_account("set", "claude", "--deep", DEEP)
        self.assertIn(DEEP, self.own.read_text())
        self.assertFalse(self.home_pin.exists())
        explicit = Path(self.tmp.name) / "explicit"
        self.run_account("set", "inherit", CRAFTSMAN_CONFIG_DIR=str(explicit))
        self.assertIn("inherit", (explicit / "models.conf").read_text())
        self.assertIn(DEEP, self.own.read_text())

    def test_a_home_pin_is_used_until_the_account_has_its_own(self):
        before = self.pin_home()
        update = self.copy("update")
        self.assertIn("claude-fable", self.run_account("apply", "--quiet", root=update))
        self.assertIn(".claude/craftsman/models.conf", self.run_account("show"))
        self.assertIn("none", self.run_account("show", CRAFTSMAN_CONFIG_DIR=str(Path(self.tmp.name) / "empty")))
        self.run_account("set", "inherit")
        self.assertIn("Saved profile: inherit", self.run_account("show"))
        self.assertEqual(self.home_pin.read_bytes(), before)

    def test_reset_does_not_leave_the_home_pin_active_or_delete_it(self):
        shipped = agent_files(self.root)
        before = self.pin_home()
        self.assertIn(".claude/craftsman/models.conf", self.run_account("reset"))
        self.assertEqual(agent_files(self.root), shipped)
        self.assertEqual(self.run_account("apply", "--quiet"), "")
        self.assertEqual(agent_files(self.root), shipped)
        self.assertEqual(self.home_pin.read_bytes(), before)

    def test_a_relative_account_folder_is_ignored_and_never_read(self):
        planted = Path(self.tmp.name) / "rel/craftsman/models.conf"
        planted.parent.mkdir(parents=True)
        planted.write_text("preset=claude\ndeep=haiku\nbalanced=haiku\nfast=haiku\n")
        self.assertEqual(self.run_account("apply", "--quiet", CLAUDE_CONFIG_DIR="rel"), "")
        self.pin_home()
        out = self.run_account("apply", "--quiet", root=self.copy("update"), CLAUDE_CONFIG_DIR="rel")
        self.assertIn("claude-fable", out)
        self.assertIn("deep=haiku", planted.read_text())

    def test_an_account_pin_that_cannot_be_read_is_reported_not_skipped(self):
        self.pin_home()
        self.own.parent.mkdir(parents=True)
        self.own.mkdir()
        self.assertIn("not a readable file", self.run_account("apply", "--quiet", code=1))
        self.own.rmdir()
        if os.name != "nt":
            self.own.symlink_to("missing")
            self.assertIn("not a readable file", self.run_account("apply", "--quiet", code=1))
            self.own.unlink()
        if not NO_MODES:
            self.own.write_text("preset=claude\n")
            self.own.chmod(0)
            self.assertIn("not a readable file", self.run_account("apply", "--quiet", code=1))

    # Git Bash fills in a missing HOME, so on Windows these calls would reach the real home folder.
    @unittest.skipIf(os.name == "nt", "HOME cannot be left unset for Git Bash")
    def test_home_is_needed_only_when_no_other_folder_is_set(self):
        self.run_account("set", "inherit", HOME=None)
        self.assertIn("Saved profile: inherit", self.run_account("show", HOME=None))
        self.run_account("reset", HOME=None)
        self.assertIn("none", self.run_account("show", HOME=None))
        self.assertIn("CLAUDE_CONFIG_DIR", self.run_account("set", "claude", HOME=None, CLAUDE_CONFIG_DIR="", code=1))

    def test_reset_removes_the_only_pin(self):
        self.run_account("set", "inherit")
        self.run_account("reset")
        self.assertFalse(self.own.exists())
        for config in ("", str(self.home_pin.parents[1])):
            self.pin_home()
            self.run_account("reset", CLAUDE_CONFIG_DIR=config)
            self.assertFalse(self.home_pin.exists(), config)


class SavedNames(PluginCopy):
    def save(self, text):
        folder = Path(self.tmp.name) / "conf"
        folder.mkdir(exist_ok=True)
        (folder / "models.conf").write_bytes(text)

    def test_a_profile_saved_on_windows_is_applied(self):
        # A byte order mark, CR LF line ends and no end on the last line.
        self.save(b"\xef\xbb\xbfpreset=claude\r\ndeep=fable\r\nbalanced=sonnet\r\nfast=haiku")
        self.assertIn("(fable/sonnet/haiku)", self.run_script("apply", "--quiet"))
        files = b"".join(agent_files(self.root).values())
        self.assertIn(b"model: fable  # tier: deep", files)
        self.assertNotIn(b"\r", files)

    def test_a_saved_former_name_is_kept_and_named_as_behind(self):
        for preset, deep, balanced, fast, tiers in (
                ("openai", "gpt-6-astra", "gpt-6.1-sol", "gpt-6-luna", "deep, balanced"),
                ("gemini", "gemini-4-argon", "gemini-3.8-flash", "gemini-3.5-flash-lite", "deep")):
            with self.subTest(preset):
                self.run_script("reset")
                self.save(f"preset={preset}\ndeep={deep}\nbalanced={balanced}\nfast={fast}\n".encode())
                said = self.run_script("apply", "--quiet")
                self.assertEqual(len(said.splitlines()), 1)
                self.assertIn(f"({deep}/{balanced}/{fast})", said)
                self.assertIn(f"names a newer model for: {tiers}. Setting it again drops your own names: "
                              f"/craftsman:models set {preset}", said)
                self.assertIn(f"note: The {preset} preset", self.run_script("show"))
                self.assertEqual(self.run_script("apply", "--quiet"), "")

    def test_current_names_and_a_persons_own_choice_get_no_note(self):
        for args in (("openai",), ("gemini",), ("openai", "--fast", "local-model"), ("custom", "--deep", "gpt-6-astra")):
            with self.subTest(args):
                self.run_script("set", *args)
                for command in ("show", "apply"):
                    self.assertNotIn("newer model", self.run_script(command))


class SessionStart(PluginCopy):
    HOSTS = {"claude": {"CLAUDE_PLUGIN_ROOT": "x"}, "cursor": {"CURSOR_PLUGIN_ROOT": "x"}, "other": {}}

    def context(self, conf, host="claude", **more):
        shutil.copytree(PLUGIN / "hooks", self.root / "hooks", dirs_exist_ok=True)
        folder = Path(self.tmp.name) / "conf"
        folder.mkdir(exist_ok=True)
        (folder / "models.conf").write_bytes(conf)
        env = {"PATH": os.environ["PATH"], "HOME": self.tmp.name, "CRAFTSMAN_CONFIG_DIR": str(folder),
               "CRAFTSMAN_PLUGIN_ROOT": str(self.root), "CRAFTSMAN_OVERLAY_CEILING": self.tmp.name, **self.HOSTS[host],
               **more}
        r = subprocess.run([BASH, str(self.root / "hooks/session-start")], env=env, cwd=self.tmp.name,
                           capture_output=True, input=json.dumps({"cwd": self.tmp.name}).encode(), timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout.decode("utf-8"))
        return {"claude": lambda: out["hookSpecificOutput"]["additionalContext"],
                "cursor": lambda: out["additional_context"], "other": lambda: out["additionalContext"]}[host]()

    def test_a_rejected_pin_is_reported_in_one_short_clean_line(self):
        conf = b"preset=claude\ndeep=CANARY \x1b[31m\xff\"\\" + b"A" * 5000 + b"\nbalanced=sonnet\nfast=haiku\n"
        for host in self.HOSTS:
            with self.subTest(host=host):
                lines = [l for l in self.context(conf, host).splitlines() if "model profile" in l]
                self.assertEqual(len(lines), 1)
                self.assertRegex(lines[0], "was not applied.*/craftsman:models")
                self.assertNotIn(self.tmp.name, lines[0])
                self.assertLess(len(lines[0]), 450)
                self.assertTrue(lines[0].isprintable())
                self.assertNotIn("CANARY", lines[0])

    def test_a_pin_that_applies_gets_one_note(self):
        good = b"preset=claude\ndeep=fable\nbalanced=sonnet\nfast=haiku\n"
        self.assertIn("Re-applied craftsman model profile 'claude' (fable/sonnet/haiku)", self.context(good))
        self.assertNotIn("model profile", self.context(good))

    def test_a_former_name_is_mentioned_once_in_the_note(self):
        old = b"preset=openai\ndeep=gpt-6-astra\nbalanced=gpt-6.1-sol\nfast=gpt-6-luna\n"
        self.assertIn("drops your own names: /craftsman:models set openai", self.context(old))
        self.assertNotIn("newer model", self.context(old))

    def test_free_text_in_the_preset_never_reaches_the_session(self):
        noisy = b"preset=CANARY \x1b[31m\xff" + b"A" * 5000 + b"\ndeep=opus\nbalanced=sonnet\nfast=haiku\n"
        text = self.context(noisy)
        self.assertRegex(text, "was not applied.*/craftsman:models")
        self.assertNotIn("CANARY", text)

    def test_apply_runs_once_and_its_exit_code_decides(self):
        script, calls = self.root / "scripts/craftsman-models", Path(self.tmp.name) / "calls"
        for code, want in ((0, "Re-applied it"), (1, "was not applied")):
            calls.write_text("")
            script.write_bytes((f'#!/usr/bin/env bash\necho x >> "$HOME/calls"\necho "Re-applied it"\n'
                              f'echo CANARY >&2\n[ "$(wc -l < "$HOME/calls")" -gt 1 ] || exit {code}\n').encode())
            text = self.context(b"")
            self.assertIn(want, text)
            self.assertNotIn("CANARY", text)
            self.assertEqual(calls.read_text().split(), ["x"])

    def test_only_what_the_script_prints_on_stdout_is_passed_on(self):
        script = self.root / "scripts/craftsman-models"
        script.write_bytes(b'#!/usr/bin/env bash\necho "Re-applied FORGED" >&2\n')
        self.assertNotIn("FORGED", self.context(b""))

    def test_the_hook_rewrites_its_own_agents_whatever_the_environment_says(self):
        other = self.copy("other")
        shipped = agent_files(other)
        good = b"preset=claude\ndeep=fable\nbalanced=sonnet\nfast=haiku\n"
        self.assertIn("Re-applied", self.context(good, CRAFTSMAN_PLUGIN_ROOT=str(other)))
        self.assertEqual(agent_files(other), shipped)
        self.assertNotEqual(agent_files(self.root), shipped)


class Frontmatter(unittest.TestCase):
    def test_a_value_that_starts_like_yaml_syntax_is_quoted(self):
        """`argument-hint: [--blind] <file>` is a broken YAML list. Strict plugin validation doesn't catch it."""
        for path in sorted([*(PLUGIN / "commands").glob("*.md"), *(PLUGIN / "agents").glob("*.md"),
                            *(PLUGIN / "skills").glob("*/SKILL.md")]):
            front = path.read_text(encoding="utf-8").split("\n---", 1)[0]
            for line in front.splitlines()[1:]:
                value = re.match(r"[\w-]+: +(.*)", line)
                if value and value.group(1)[0] in "[{&*!|>%@`" and value.group(1) not in ("|", ">", ">-", "|-"):
                    self.fail(f"{path.relative_to(PLUGIN)}: quote this value: {line}")


if __name__ == "__main__":
    unittest.main()
