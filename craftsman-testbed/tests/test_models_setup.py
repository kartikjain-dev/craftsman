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

    def run_script(self, *args, root=None, **env):
        root = root or self.root
        base = {"PATH": os.environ["PATH"], "HOME": self.tmp.name, "CRAFTSMAN_PLUGIN_ROOT": str(root),
                "CRAFTSMAN_CONFIG_DIR": str(Path(self.tmp.name) / "conf")}
        r = subprocess.run([BASH, str(root / "scripts/craftsman-models"), *args], env=dict(base, **env),
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout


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

    def test_reset_removes_the_only_pin(self):
        self.run_account("set", "inherit")
        self.run_account("reset")
        self.assertFalse(self.own.exists())
        for config in ("", str(self.home_pin.parents[1])):
            self.pin_home()
            self.run_account("reset", CLAUDE_CONFIG_DIR=config)
            self.assertFalse(self.home_pin.exists(), config)


class SessionStart(PluginCopy):
    HOSTS = {"claude": {"CLAUDE_PLUGIN_ROOT": "x"}, "cursor": {"CURSOR_PLUGIN_ROOT": "x"}, "other": {}}

    def context(self, conf, host="claude"):
        shutil.copytree(PLUGIN / "hooks", self.root / "hooks", dirs_exist_ok=True)
        folder = Path(self.tmp.name) / "conf"
        folder.mkdir(exist_ok=True)
        (folder / "models.conf").write_bytes(conf)
        env = {"PATH": os.environ["PATH"], "HOME": self.tmp.name, "CRAFTSMAN_CONFIG_DIR": str(folder),
               "CRAFTSMAN_PLUGIN_ROOT": str(self.root), "CRAFTSMAN_OVERLAY_CEILING": self.tmp.name, **self.HOSTS[host]}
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
                self.assertRegex(lines[0], "was not applied .*deep model.*models")
                self.assertLess(len(lines[0]), 450)
                self.assertTrue(lines[0].isprintable())
                self.assertNotIn("CANARY", lines[0])

    def test_a_pin_that_applies_keeps_its_note_clean(self):
        good = b"preset=claude\ndeep=fable\nbalanced=sonnet\nfast=haiku\n"
        self.assertIn("Re-applied craftsman model profile 'claude' (fable/sonnet/haiku)", self.context(good))
        self.assertNotIn("model profile", self.context(good))
        noisy = b"preset=\x1b[31m\xff" + b"A" * 5000 + b"\ndeep=opus\nbalanced=sonnet\nfast=haiku\n"
        line = next(l for l in self.context(noisy).splitlines() if "model profile" in l)
        self.assertTrue(line.isprintable())
        self.assertLess(len(line), 450)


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
