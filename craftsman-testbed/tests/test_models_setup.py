#!/usr/bin/env python3
"""craftsman-models on disposable copies of the plugin, and command frontmatter. No model, no network.

    python3 craftsman-testbed/tests/test_models_setup.py
"""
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


class Models(unittest.TestCase):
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
