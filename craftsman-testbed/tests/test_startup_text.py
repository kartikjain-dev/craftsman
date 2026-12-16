#!/usr/bin/env python3
"""Guards the text Craftsman adds to every session: agent descriptions and the SessionStart hook.

    python3 craftsman-testbed/tests/test_startup_text.py

Trimming must not change when an agent is picked or drop a rule, and the text must not grow back.
A new trigger belongs here too. Stdlib only, no model.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[2] / "craftsman-plugin"
BASH = os.environ.get("CRAFTSMAN_TEST_BASH", "bash")

# Requests that must keep pointing at each agent.
TRIGGERS = {
    "cicd-debugger": ["CI failing", "pipeline broken", "GitHub Actions error", "workflow failing",
        "why is CI red", "build passes locally but fails in CI"],
    "coder": ["implement", "add this", "fix this bug", "write the code for", "build this feature"],
    "debugger": ["debug", "why is this failing", "root cause", "test is failing", "crash", "unexpected behavior",
        "this used to work"],
    "dependency-auditor": ["audit dependencies", "check for vulnerable packages", "find unused dependencies",
        "upgrade recommendations", "dependency health"],
    "docs-writer": ["update the README", "write docs for", "document this API", "update the changelog",
        "add documentation for", "write architecture notes"],
    "orchestrator": ["orchestrate this", "run the full pipeline", "handle this end to end",
        "coordinate the agents for"],
    "planner": ["plan this", "how should I approach", "what files need to change for", "break this down",
        "what's the best way to"],
    "refactor-agent": ["refactor", "extract method", "rename", "restructure", "move to a separate file",
        "clean up this module"],
    "release-prep": ["ready to release", "pre-release check", "before I ship", "release checklist",
        "are we good to deploy"],
    "requirements-analyst": ["what should I be asking about", "what's unclear in this request",
        "draft requirements questions for"],
    "researcher": ["how does X work", "what is the difference between", "is X compatible with version Y",
        "best practice for", "look this up", "what does this API do"],
    "reviewer": ["review", "check this code", "look for bugs in", "PR review", "check this diff"],
    "security": ["security audit", "find vulnerabilities", "check for secrets", "is this safe to release",
        "CVE scan", "before release"],
    "tester": ["write tests for", "add tests", "missing coverage in", "regression test for", "test this class",
        "coverage gaps"],
    "ui-designer": ["build this screen", "create a component", "improve the styling", "fix the layout",
        "make this responsive", "theme this", "polish the UI", "add a dialog/sheet/animation", "add transitions",
        "make the UI feel faster", "modernize the UI"],
}

# Limits and hand-offs a caller needs before choosing the agent.
BOUNDARIES = {
    "cicd-debugger": ["Read-only", "flaky steps", "hands the fix location to coder"],
    "coder": ["smallest possible diff", "no unrelated cleanup or refactoring"],
    "debugger": ["Read-only", "never edits code or patches symptoms", "root cause", "reproduction to coder"],
    "dependency-auditor": ["Read-only", "known-vulnerable", "PASS/FAIL/SKIP"],
    "docs-writer": ["grounded only in what the code does now"],
    "orchestrator": ["when you want it managed automatically", "security gates", "small, explicitly-scoped changes straight to coder"],
    "planner": ["before any non-trivial change", "Read-only"],
    "refactor-agent": ["when restructuring is the explicit task", "all callers first"],
    "release-prep": ["signing", "PASS/FAIL/SKIP", "Ready to ship"],
    "requirements-analyst": ["Read-only", "never asks the user itself", "/craftsman:discover"],
    "researcher": ["codebase first", "Never writes files"],
    "reviewer": ["Read-only", "CRITICAL/HIGH/MEDIUM/LOW", "before merging any change"],
    "security": ["secrets", "git history", "OWASP", "injection", "over-permissioned", "Android", "Spring Boot", "PASS/FAIL"],
    "tester": ["Never modifies production code"],
    "ui-designer": ["Minimal diff", "when chrome-devtools is approved", "accessibility", "audits and modernizes"],
}

HOOK_RULES = [
    "Invoke its skills with the Skill tool whenever their description applies, without waiting for an agent",
    "End a completed nontrivial task with separate Status and Caveats sections",
    "Commit, push and open PRs only when asked",
    "Hard rule across every agent in this plugin: never add a file, dependency, or code beyond the literal request without asking first",
    "record the integration-first L1 reuse check",
    "A new capability needs L2 before building",
    "For any repository discovery, use github-repo-scout as a source",
    "Before retrying a command or approach that failed, check ~/.claude/craftsman-memory/environment-quirks.md",
    "prefer graphify for navigation over raw browsing",
]


def descriptions():
    found = {}
    for path in (PLUGIN / "agents").glob("*.md"):
        found[path.stem] = re.search(r'^description: "(.*)"$', path.read_text(encoding="utf-8"), re.M).group(1)
    return found


def reminder():
    """The fixed part of the hook text, from a run with an empty home and project."""
    with tempfile.TemporaryDirectory() as tmp:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CRAFTSMAN_", "CURSOR_", "COPILOT_", "XDG_"))}
        env.update(HOME=tmp, USERPROFILE=tmp, CLAUDE_PLUGIN_ROOT=str(PLUGIN), CRAFTSMAN_OVERLAY_CEILING=tmp)
        out = subprocess.run([BASH, str(PLUGIN / "hooks" / "session-start")], cwd=tmp, env=env, capture_output=True,
                             text=True, encoding="utf-8", input=json.dumps({"cwd": tmp}), timeout=60)
    return json.loads(out.stdout)["hookSpecificOutput"]["additionalContext"]


class StartupText(unittest.TestCase):
    def test_no_phrase_points_at_two_agents(self):
        phrases = [p for listed in TRIGGERS.values() for p in listed]
        self.assertEqual(len(phrases), len(set(phrases)))

    def test_every_agent_keeps_its_triggers_and_limits(self):
        found = descriptions()
        self.assertEqual(set(found), set(TRIGGERS))
        self.assertEqual(set(found), set(BOUNDARIES))
        for name, text in found.items():
            listed = text.split("Use for: ", 1)[1].rstrip(".").split(", ")
            if name == "reviewer":  # its list ends with a condition, not a phrase
                self.assertEqual(listed.pop(), "or before merging any change")
            self.assertEqual(listed, TRIGGERS[name], f"{name}: update TRIGGERS when triggers change on purpose")
            for phrase in BOUNDARIES[name]:
                self.assertIn(phrase, text, name)

    def test_hook_keeps_every_rule_and_names_every_skill(self):
        text = reminder()
        for rule in HOOK_RULES:
            self.assertIn(rule, text)
        for skill in (PLUGIN / "skills").glob("*/SKILL.md"):
            self.assertRegex(text, rf"(?<![\w-]){re.escape(skill.parent.name)}(?![\w-])")

    def test_only_universal_rules_sit_under_every_task(self):
        always, conditional = reminder().split("For every task:", 1)[1].split("When it applies:", 1)
        for rule in HOOK_RULES[1:4]:
            self.assertIn("\n- " + rule, always)
        for rule in ("For build or change requests, record", "For any repository discovery, use github-repo-scout",
                     "Before retrying a command"):
            self.assertIn("\n- " + rule, conditional)

    def test_rules_dropped_here_still_live_where_they_apply(self):
        homes = {
            "commands/init.md": ["asks for confirmation before writing", "Do not write anything until the user confirms"],
            "agents/orchestrator.md": ["Maximum 2 repairs per gate"],
            "agents/security.md": ["Git history scan"],
            "agents/debugger.md": ["systematic-debugging"],
            "agents/refactor-agent.md": ["Run the build/test suite first"],
        }
        for path, rules in homes.items():
            text = (PLUGIN / path).read_text(encoding="utf-8")
            for rule in rules:
                self.assertIn(rule, text, path)

    def test_text_stays_small(self):
        for name, text in descriptions().items():
            self.assertLess(len(text), 620, name)
        self.assertLess(sum(map(len, descriptions().values())), 4600)
        self.assertLess(len(reminder()), 1900)


if __name__ == "__main__":
    unittest.main()
