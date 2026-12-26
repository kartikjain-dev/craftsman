#!/usr/bin/env python3
"""Install this checkout into the real Claude Code and Codex CLIs, in a throwaway home.

    python3 craftsman-testbed/smoke_install.py [claude] [codex]

On Windows the export script runs in Git for Windows' bash, and the exported skills go to the
project's own `.agents/skills`: Codex there asks the system for the user's folder, so HOME cannot move it.
Codex still reads the real `~/.agents/skills`, so the check fails if it offers a Craftsman skill before the export.

No login and no model call. What it installs goes into a temporary directory. With no names it checks
both CLIs. A CLI that is not installed is reported as SKIP and makes the run fail, so a missing tool is
never read as a pass; name only the CLIs you want checked to leave one out.
"""
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import shutil
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / "craftsman-plugin"
SKILLS = {p.parent.name for p in PLUGIN.glob("skills/*/SKILL.md")}
COMMANDS = {p.stem for p in PLUGIN.glob("commands/*.md")}
AGENTS = {p.stem for p in PLUGIN.glob("agents/*.md")}
HOOKS = set(json.loads((PLUGIN / "hooks/hooks.json").read_text(encoding="utf-8"))["hooks"])
MCP_SERVERS = set(json.loads((PLUGIN / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"])


def run(env, *args, cwd=None):
    # Windows starts an npm shim such as claude.cmd only when it is named by its full path.
    program = shutil.which(str(args[0])) or str(args[0])
    out = subprocess.run([program, *map(str, args[1:])], env=env, cwd=cwd, capture_output=True, encoding="utf-8", timeout=120)
    assert out.returncode == 0, f"{args[0]} {args[1]}: exit {out.returncode}\n{out.stdout[-1500:]}{out.stderr[-1500:]}"
    return out.stdout


def script(path):
    """The command that runs one of the repository's bash scripts."""
    if os.name != "nt":
        return [path]
    # Git's own bash: a bare `bash` on Windows can be WSL's, which sees another file system.
    for root in Path(shutil.which("git") or "").parents:
        if (root / "bin" / "bash.exe").is_file():
            return [root / "bin" / "bash.exe", path.as_posix()]
    raise AssertionError("Git for Windows' bash was not found")


def same(what, found, expected):
    assert found == expected, f"{what}: missing {sorted(expected - found)}, unexpected {sorted(found - expected)}"


def claude(home, env):
    env = {**env, "CLAUDE_CONFIG_DIR": str(home / "claude")}
    run(env, "claude", "plugin", "validate", "--strict", PLUGIN)
    run(env, "claude", "plugin", "marketplace", "add", REPO)
    run(env, "claude", "plugin", "install", "craftsman@craftsman")
    details = run(env, "claude", "plugin", "details", "craftsman@craftsman")

    def listed(kind):
        match = re.search(rf"^\s*{kind} \(\d+\)  (.*)$", details, re.M)
        assert match, f"no {kind} line in the plugin details"
        return {name.strip() for name in match.group(1).split("  (")[0].split(",")}
    same("skills and commands", listed("Skills"), SKILLS | COMMANDS)
    same("agents", listed("Agents"), AGENTS)
    same("hook events", listed("Hooks"), HOOKS)
    same("MCP servers", listed("MCP servers"), MCP_SERVERS)
    run(env, "claude", "plugin", "uninstall", "craftsman@craftsman")
    assert "craftsman@craftsman" not in run(env, "claude", "plugin", "list"), "still listed after uninstall"
    run(env, "claude", "plugin", "marketplace", "remove", "craftsman")
    assert "craftsman" not in run(env, "claude", "plugin", "marketplace", "list"), "marketplace still listed"
    upgrade(home, env)


def upgrade(home, env):
    """Install these files under an older version number, put the real number back, and update."""
    source = home / "marketplace"
    for part in (".claude-plugin", PLUGIN.name):
        shutil.copytree(REPO / part, source / part)
    manifests = {p: p.read_text(encoding="utf-8") for p in (
        source / ".claude-plugin/marketplace.json", source / PLUGIN.name / ".claude-plugin/plugin.json")}
    current = json.loads(manifests[source / PLUGIN.name / ".claude-plugin/plugin.json"])["version"]

    def installed():
        plugins = json.loads(run(env, "claude", "plugin", "list", "--json"))
        return [p["version"] for p in plugins if p["id"] == "craftsman@craftsman"]
    for path, text in manifests.items():
        path.write_text(text.replace(f'"{current}"', '"0.0.1"'), encoding="utf-8")
    run(env, "claude", "plugin", "marketplace", "add", source)
    run(env, "claude", "plugin", "install", "craftsman@craftsman")
    assert installed() == ["0.0.1"], f"older version: {installed()}"
    for path, text in manifests.items():
        path.write_text(text, encoding="utf-8")
    assert installed() == ["0.0.1"], f"the list reads the source, so this test proves nothing: {installed()}"
    run(env, "claude", "plugin", "marketplace", "update", "craftsman")
    run(env, "claude", "plugin", "update", "craftsman@craftsman")
    assert installed() == [current], f"after the update: {installed()}, expected {current}"


def codex(home, env):
    export = script(PLUGIN / "scripts" / "craftsman-export")
    project = home / "project"
    project.mkdir()
    run(env, "git", "init", "-q", cwd=project)
    skills, where, note = home / ".agents/skills", [], ""
    if os.name == "nt":
        skills = project / ".agents/skills"
        # Relative to the project: the export script reads `C:/...` as a relative path.
        where, note = ["--skills-dir", ".agents/skills"], ", skills loaded from the project folder"
    # CODEX_HOME moves Codex's own folder on every system. The export script does not get it: it reads a
    # Windows path as relative.
    (home / ".codex").mkdir(exist_ok=True)  # Codex refuses a CODEX_HOME that does not exist
    codex_env = {**env, "CODEX_HOME": str(home / ".codex")}
    seen = lambda: run(codex_env, "codex", "debug", "prompt-input", cwd=project)  # noqa: E731
    skill_line = lambda name: re.compile(rf"(?m)(?:^|\\n)- {re.escape(name)}: ")  # noqa: E731
    before = seen()
    same("skills before export", {s for s in SKILLS if skill_line(s).search(before)}, set())
    run(env, *export, "codex", *where, cwd=project)
    same("agent files", {p.stem.removeprefix("craftsman_").replace("_", "-") for p in (home / ".codex/agents").glob("craftsman_*.toml")}, AGENTS)
    prompt = seen()
    same("skills Codex offers the model", {s for s in SKILLS if skill_line(s).search(prompt)}, SKILLS)
    run(env, *export, "codex", "--uninstall", *where, cwd=project)
    left = [str(p.relative_to(home)) for d in (home / ".codex/agents", skills) for p in d.glob("*")]
    left += [str(p.relative_to(home)) for p in (home / ".codex").glob("craftsman*")]
    assert not left, f"left after uninstall: {left}"
    prompt = seen()
    same("skills after uninstall", {s for s in SKILLS if skill_line(s).search(prompt)}, set())
    return note


def main(names):
    checks = {"claude": claude, "codex": codex}
    unknown = set(names) - set(checks)
    if unknown:
        sys.exit(f"unknown CLI: {', '.join(sorted(unknown))}")
    failed = False
    for name in names or checks:
        if not shutil.which(name):
            print(f"SKIP {name}: not installed, so not checked")
            failed = True
            continue
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            keep = ("PATH", "PATHEXT", "SYSTEMROOT", "COMSPEC", "TMPDIR", "TEMP", "TMP", "LANG")
            env = {k: os.environ[k] for k in keep if k in os.environ}
            env.update(HOME=str(home), USERPROFILE=str(home), TERM="dumb",
                       APPDATA=str(home / "AppData/Roaming"), LOCALAPPDATA=str(home / "AppData/Local"))
            version = run(env, name, "--version").strip().splitlines()[0]
            try:
                note = checks[name](home, env) or ""
                print(f"PASS {name} ({version}, {platform.system()} {platform.release()}{note})")
            except (AssertionError, subprocess.TimeoutExpired) as exc:
                print(f"FAIL {name} ({version}): {exc}")
                failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
