#!/usr/bin/env python3
"""Guards the text Craftsman adds to every session: agent, skill and command descriptions and the SessionStart hook.
Also guards the handoff text the orchestrate command and the orchestrator share.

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
    "End a completed nontrivial task with separate Status and Caveats sections",
    "record the integration-first L1 reuse check",
    "A new capability needs L2 before building",
    "Ask before adding a dependency, a service or a capability nobody asked for",
    "during an approved autopilot run, follow its brief instead",
    "check ~/.claude/craftsman-memory/environment-quirks.md",
    '`graphify query "<question>"` can answer',
]


# Requests and limits that decide when a skill or command is picked.
SKILL_PHRASES = {
    "autopilot-rules": ["Use during a /craftsman:autopilot run", "resuming one from its checkpoint"],
    "caveats-and-status": ["before reporting a nontrivial task complete", "Status and Caveats"],
    "commit-craft": ["git commit, branch or pull request"],
    "environment-memory": ["failed once", "quirk"],
    "github-repo-scout": ["trending repos", "most-starred repos", "is there a repo/library/tool for X",
        "open-source alternative", "legit or maintained", "popular", "repo of the day/week/month",
        "even if GitHub isn't named"],
    "graphify-recurring-bugs": ["root-causing a bug", "graphify-out/graph.json", "No-op without a graph"],
    "ideation-first": ["before planning a new feature or greenfield refactor", "aren't pinned down", "quick (default) or deep"],
    "implicit-state-machines": ["what are the states of X", "map the lifecycles", "status/state/stage column",
        "busy/in-flight flag", "Read-only"],
    "instagram-research": ["Instagram Reel link", "Saved collection", "playlist"],
    "integration-first": ["every build or change request", "dependency, service, infrastructure",
        "build or buy", "is there a tool for this", "should we integrate X", "AWAITING_OWNER_DECISION",
        "before designing or writing code", "even a CSV export"],
    "logging-tradeoffs": ["deliberate shortcut", "already be logged"],
    "open-source-launch": ["launch, promote or grow", "GitHub Pages", "plugin directory", "release campaign",
        "approved separately"],
    "reverse-engineer": ["reverse engineer", "undocumented API", "without source", "file or wire format",
        "ported or rewritten", "decompile", "nobody understands", "Read-only until findings are agreed"],
    "smallest-change-first": ["before writing new code", "dependency", "ask before adding anything beyond the request"],
    "spec-verification": ["only when a caller opts in", "--blind", "--risk medium|high", "Adds to review and CI"],
    "ui-craft": ["writing or changing any UI", "styling, layout", "Compose, Flutter, React, SwiftUI, web",
        "modernize or speed up"],
    "workspace-overlays": ["start of work in any repository", "per-repository agent instructions", "Codex",
        "out of the generic framework"],
    "youtube-research": ["YouTube link", "playlist"],
}
# Limits a command's description is the only short place to state.
COMMAND_PHRASES = {
    "doctor": ["--fix", "confirming each", "Git Bash", "graphify", "python3 stub", "sandbox"],
    "init": ["asks for confirmation before writing anything"],
    "launch": ["readiness", "report"],
    "models": ["Fable", "OpenAI", "Gemini", "local model", "Codex"],
    "quick": ["skipping the full plan/test/review pipeline"],
    "review": ["no full orchestrator pipeline"],
    "security": ["no full orchestrator pipeline"],
}


def descriptions(pattern="agents/*.md", name=lambda path: path.stem):
    found = {}
    for path in PLUGIN.glob(pattern):
        found[name(path)] = re.search(r'^description: "?(.*?)"?$', path.read_text(encoding="utf-8"), re.M).group(1)
    return found


def skill_descriptions():
    return descriptions("skills/*/SKILL.md", lambda path: path.parent.name)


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

    def test_hook_keeps_every_rule(self):
        text = reminder()
        for rule in HOOK_RULES:
            self.assertIn(rule, text)

    def test_rules_dropped_here_still_live_where_they_apply(self):
        homes = {
            "commands/init.md": ["asks for confirmation before writing", "Do not write anything until the user confirms"],
            "agents/orchestrator.md": ["Maximum 2 repairs per gate"],
            "agents/security.md": ["Git history scan"],
            "agents/debugger.md": ["systematic-debugging"],
            "agents/refactor-agent.md": ["Run the build/test suite first"],
            "skills/commit-craft/SKILL.md": ["Only commit, push, or open a PR when the user asks"],
            "skills/integration-first/SKILL.md": ["`github-repo-scout` for OSS"],
            "skills/smallest-change-first/SKILL.md": ["stop and ask the user first"],
        }
        for path, rules in homes.items():
            text = (PLUGIN / path).read_text(encoding="utf-8")
            for rule in rules:
                self.assertIn(rule, text, path)

    def test_text_stays_small(self):
        for name, text in descriptions().items():
            self.assertLess(len(text), 620, name)
        self.assertLess(sum(map(len, descriptions().values())), 4600)
        self.assertLess(len(reminder()), 900)
        for name, text in {**skill_descriptions(), **descriptions("commands/*.md")}.items():
            self.assertLess(len(text), 420, name)
        self.assertLess(sum(map(len, skill_descriptions().values())), 4400)
        self.assertLess(sum(map(len, descriptions("commands/*.md").values())), 1250)

    def test_every_skill_keeps_its_triggers(self):
        found = skill_descriptions()
        self.assertEqual(set(found), set(SKILL_PHRASES))
        for name, phrases in SKILL_PHRASES.items():
            for phrase in phrases:
                self.assertIn(phrase, found[name], name)
        found = descriptions("commands/*.md")
        for name, phrases in COMMAND_PHRASES.items():
            for phrase in phrases:
                self.assertIn(phrase, found[name], name)


def flat(path):
    return " ".join((PLUGIN / path).read_text(encoding="utf-8").replace("\n>", "\n").split())


def tool_calls(text):
    """Where text runs yt-dlp or whisper: the name with something after it, in a code block, in a code
    span, at the start of a line or after ; & | (. Anywhere else a flag after it marks a call."""
    fenced = False
    for line in re.finditer(r".+", text):
        if line.group().lstrip(" \t>").startswith(("```", "~~~")):
            fenced = not fenced
            continue
        for name in re.finditer(r"(?<![\w-])(?:yt-dlp|whisper) (?=[^`\n])", line.group()):
            before, after = line.group()[:name.start()], line.group()[name.end() - 1:]
            if (fenced or before.count("`") % 2 or re.search(r"(?:^|[;&|(])[ \t]*\Z", before)
                    or re.match(r"[^`]* --?\w", after)):
                yield line.start() + name.start()


class DownloaderCalls(unittest.TestCase):
    """yt-dlp reads a config file from the current folder, and that file can make it run commands."""

    def test_what_counts_as_a_call(self):
        for text in ("```\ntimeout 600 whisper a.mp3\n```", "run `timeout 600 whisper a.mp3`", "whisper a.mp3",
                     "- timeout 600 whisper a.mp3 --model base", "x && yt-dlp URL", "nice yt-dlp -x URL",
                     "~~~sh\nenv A=1 yt-dlp URL\n~~~", "`/usr/bin/whisper a.mp3`"):
            self.assertEqual(len(list(tool_calls(text))), 1, text)
        for text in ("give `whisper` the path", "use `faster-whisper` or whisper to transcribe",
                     "```\nx\n```\nthen whisper writes it", "`faster-whisper --help`", "`yt-dlp` with `--ignore-config`"):
            self.assertEqual(list(tool_calls(text)), [], text)

    def test_every_yt_dlp_call_ignores_config_files(self):
        found = set()
        for path in sorted(PLUGIN.rglob("*.md")):
            text = path.read_text(encoding="utf-8")
            for at in tool_calls(text):
                if text.startswith("yt-dlp", at):
                    found.add(path.parent.name)
                    self.assertIn("--ignore-config", re.match(r"[^`\n]+", text[at:]).group(), path.parent.name)
        self.assertGreaterEqual(found, {"instagram-research", "youtube-research"})

    def test_no_download_or_transcription_runs_from_the_project_folder(self):
        # On Windows a program can be started from the current folder, where a project can plant one.
        found = set()
        for path in sorted(PLUGIN.rglob("*.md")):
            text = path.read_text(encoding="utf-8")
            for at in tool_calls(text):
                found.add((path.parent.name, text[at:].split()[0]))
                self.assertRegex(text[:at], r"cd (?:/|'WORKDIR') && \Z", f"{path.parent.name}: {text[at:at + 60]}")
        self.assertGreaterEqual(found, {("instagram-research", "yt-dlp"), ("youtube-research", "yt-dlp"),
                                        ("youtube-research", "whisper")})


class SharedHandoff(unittest.TestCase):
    """One handoff contract, kept in the orchestrator, used by the command too."""

    BRIEF = ["GOAL:", "ACCEPTANCE CHECK:", "PATHS:", "INPUT:", "LIMITS:", "EVIDENCE NEEDED:"]
    BLOCK = ["STATUS: PASS | FAIL | BLOCKED", "FILES CHANGED:", "VERIFIED BY:", "EVIDENCE:", "CAVEATS:"]

    def contract(self):
        text = (PLUGIN / "agents/orchestrator.md").read_text(encoding="utf-8")
        self.assertEqual(text.count("\n### Handoff contract\n"), 1)
        return text.split("\n### Handoff contract\n", 1)[1].split("\n### ", 1)[0]

    def test_there_is_one_copy(self):
        for line in ("STATUS: PASS | FAIL | BLOCKED", "ACCEPTANCE CHECK: <"):
            found = [path.relative_to(PLUGIN).as_posix() for path in sorted(PLUGIN.rglob("*.md"))
                     for _ in range(path.read_text(encoding="utf-8").count(line))]
            self.assertEqual(found, ["agents/orchestrator.md"], line)

    def test_the_brief_and_the_block_keep_their_fields(self):
        lines = [line[2:] for line in self.contract().splitlines() if line.startswith("> ")]
        fields = [next((f for f in self.BRIEF + self.BLOCK if line.startswith(f)), None) for line in lines]
        self.assertEqual([f for f in fields if f], self.BRIEF + self.BLOCK)

    def test_the_brief_asks_for_the_exact_task_and_a_diff_the_role_can_read(self):
        text = " ".join(self.contract().replace("\n>", "\n").split())
        for line in ("GOAL: <the exact task, and this role's part of it>",
                     "PATHS: <files to read or change; SHAs only for committed work, to a role with a shell>",
                     "LIMITS: <project constraints, approved scope, what not to touch, shell syntax for builds>",
                     "Paste the diff when the role has no shell (`reviewer`) or the change isn't committed. "
                     "If you have no shell either, name the changed files from the implementer's block"):
            self.assertIn(line, text)

    def test_the_command_uses_the_shared_copy(self):
        step = flat("commands/orchestrate.md").split("5. **Dispatch each specialist**", 1)[1].split("6. **Gate", 1)[0]
        for rule in ("with the brief and the return block from the **Handoff contract** section",
                     "That is the only copy: don't write it from memory.",
                     "a blind reviewer gets no brief."):
            self.assertIn(rule, step)

    def test_the_command_brings_the_shared_copy_with_it(self):
        # A tool read of the plugin folder is refused in a headless run, so the file is included.
        # The quotes matter: without them a plugin path with a space includes nothing.
        lines = (PLUGIN / "commands/orchestrate.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines.count('@"${CLAUDE_PLUGIN_ROOT}/agents/orchestrator.md"'), 1)
        self.assertIn("If its text did not arrive with this command, read that file before you dispatch anyone; "
                      "if you cannot, stop and say so.", flat("commands/orchestrate.md"))

    def test_what_must_not_be_weakened(self):
        text = " ".join(self.contract().split())
        for rule in ("Pass these on word for word: the owner's request where its details matter, the owner's approval or "
                     "exception with its id and scope, the Scope brief or spec path, exact error output with the command "
                     "that failed, and a diagnosis or finding the role must act on.",
                     "keep the instructions this file adds for a role (the L1 block, the `debugger` prompt)",
                     "pass the approval on and don't ask for it again. Anything outside its scope still stops.",
                     "A repair is a new dispatch: send the brief again with what Step 4 adds.",
                     "End every dispatch prompt with:",
                     "reconstructed-from-memory block is a **gate failure**, not a pass"):
            self.assertIn(rule, text)
        self.assertIn("(max 2 per gate — and they must differ)", flat("agents/orchestrator.md"))
        self.assertIn("Maximum 2 repairs per gate", flat("agents/orchestrator.md"))
        self.assertIn("Repair at most twice per gate", flat("commands/orchestrate.md"))

    def test_blind_roles_get_nothing_else(self):
        text = " ".join(self.contract().split())
        for rule in ("A blind reviewer gets only what the `spec-verification` skill lists: the repository path, the two "
                     "SHAs and the opaque requirement hash. It gets no brief, ticket or builder output, and returns its "
                     "receipt instead of the block below.",
                     "A requirements-first `tester` gets the frozen intent only, and the builder gets the commands of "
                     "those tests, not their assertions."):
            self.assertIn(rule, text)
        self.assertIn("with only the repository path, the two SHAs and the opaque requirement hash",
                      flat("skills/spec-verification/SKILL.md"))


class SharedWritingRules(unittest.TestCase):
    """The slop and prose rules live once, inside a skill, so exports carry them too."""

    def test_users_point_to_files_that_exist(self):
        for rules, users in {
            "skills/caveats-and-status/prose.md": ["agents/docs-writer.md", "agents/reviewer.md",
                "agents/ui-designer.md", "skills/commit-craft/SKILL.md",
                "skills/caveats-and-status/SKILL.md", "skills/ui-craft/SKILL.md"],
            "skills/ui-craft/slop.md": ["agents/reviewer.md", "agents/ui-designer.md",
                "skills/ui-craft/SKILL.md"],
        }.items():
            self.assertTrue((PLUGIN / rules).is_file(), rules)
            for user in users:
                with self.subTest(rules=rules, user=user):
                    self.assertIn(Path(rules).name, (PLUGIN / user).read_text(encoding="utf-8"))

    def test_docs_writer_copy_matches_the_shared_rules(self):
        # docs-writer keeps its rules inline: it can be refused a read outside the project.
        agent = (PLUGIN / "agents/docs-writer.md").read_text(encoding="utf-8")
        shared = (PLUGIN / "skills/caveats-and-status/prose.md").read_text(encoding="utf-8")
        shared = shared.split("## Say the thing\n", 1)[1].split("## Words inside a product\n", 1)[0].splitlines()
        inline = [l for l in agent.split("### Prose rules\n", 1)[1].splitlines() if l.startswith("- ")]
        self.assertGreaterEqual(len(inline), 10)
        self.assertEqual(sorted(inline), sorted(l for l in shared if l.startswith("- ")))


if __name__ == "__main__":
    unittest.main()
