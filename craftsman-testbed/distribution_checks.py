"""Offline regression and negative controls for distribution and version reporting."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / "craftsman-plugin"


def fingerprint(root):
    entries = []
    for path in sorted(root.rglob("*")):
        data = path.read_bytes() if path.is_file() else b""
        entries.append((str(path.relative_to(root)), path.stat().st_mode,
                        hashlib.sha256(data).hexdigest()))
    return entries


def run(env, script, *args, status=0):
    result = subprocess.run([script, *args], env=env, encoding="utf-8",
                            capture_output=True, timeout=20)
    assert result.returncode == status, (result.args, result.returncode, result.stderr)
    return result.stdout


def distribution_checks(root, home, env):
    skills = home / ".agents/skills"
    skills.mkdir(parents=True)
    export = PLUGIN / "scripts/craftsman-export"

    first, second = root / "first", root / "second"
    run(env, export, "codex", "--out", first)
    run(env, export, "codex", "--out", second)
    assert fingerprint(first) == fingerprint(second)
    assert (first / "skills/github-repo-scout/scripts/scout.py").stat().st_mode & 0o100
    manifest_path = first / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    assert len(list((first / "agents").glob("*.toml"))) == len(list((PLUGIN / "agents").glob("*.md")))
    pointers = 0
    for path in first.rglob("*.toml"):
        text = tomllib.loads(path.read_text())["developer_instructions"]
        assert "CLAUDE_PLUGIN_ROOT" not in text, f"{path.name} names a path only Claude Code fills in"
        for name in re.findall(r"~/\.agents/skills/([\w./-]+\.md)", text):
            assert (first / "skills" / name).is_file(), f"{path.name} points to a missing file: {name}"
            pointers += 1
    assert pointers >= 5, pointers
    scripts = 0
    for path in first.glob("skills/*/**/*.md"):
        text = path.read_text()
        assert "CLAUDE_PLUGIN_ROOT" not in text, f"{path} names a path only Claude Code fills in"
        for name in re.findall(r"<skill base directory>/([\w./-]+)", text):
            assert (first / "skills" / path.relative_to(first).parts[1] / name).is_file(), f"{path}: no {name}"
            scripts += 1
    assert scripts >= 5, scripts
    assert manifest["files"] == {
        path.relative_to(first).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in first.rglob("*") if path.is_file() and path != manifest_path
    }
    assert manifest["version"] == json.loads(
        (PLUGIN / ".claude-plugin/plugin.json").read_text())["version"]
    run(env, export, "codex", "--check", first)
    run(env, export, "codex", "--check", first / "skills")
    print("PASS: reproducible distribution, complete hashes, and valid agent TOML")

    shutil.rmtree(first / "skills/instagram-research")
    (first / "skills/youtube-research/SKILL.md").write_text("modified")
    added = first / "skills/foreign-skill"
    added.mkdir()
    (added / "SKILL.md").write_text("added")
    manifest["version"] = "0.0.0"
    manifest_path.write_text(json.dumps(manifest))
    before = fingerprint(root)
    drift = json.loads(run(env, export, "codex", "--check", first, status=1))
    assert "instagram-research/SKILL.md" in drift["missing"]
    assert drift["changed"] == ["youtube-research/SKILL.md"]
    assert drift["extra"] == ["foreign-skill/SKILL.md"]
    assert drift["version"] == "mismatch"
    assert fingerprint(root) == before
    print("PASS: added, removed, modified, and version drift without mutation")

    foreign = root / "foreign"
    foreign.mkdir()
    (foreign / "keep").write_text("sentinel")
    alias = root / "protected-alias"
    alias.symlink_to(skills.parent, target_is_directory=True)
    claude_target = root / "account-config"
    claude_target.mkdir()
    (home / ".claude-linked").symlink_to(claude_target, target_is_directory=True)
    custom_codex = root / "codex-config"
    custom_codex.mkdir()
    additional = root / "workspace-settings"
    additional.mkdir()
    other = home / "other-config"
    guard_env = {**env, "CODEX_HOME": str(custom_codex),
                 "CRAFTSMAN_PROTECTED_DIRS": os.pathsep.join((str(additional), "", " ~/other-config "))}
    missing_parent = subprocess.run(
        [export, "codex", "--out", root / "missing-parent/leaf"], env=env,
        text=True, capture_output=True, timeout=20,
    )
    assert missing_parent.returncode == 1
    assert "parent directory must exist" in missing_parent.stderr
    assert not (root / "missing-parent").exists()
    before = fingerprint(root)

    def verify_guards(exporter):
        protected = (skills, alias / "skills", home / ".claude-new", claude_target / "dist",
                     home / ".codex", custom_codex / "dist", additional / "dist", other)
        for output in (*protected, foreign):
            result = subprocess.run([exporter, "codex", "--out", output], env=guard_env,
                                    capture_output=True, timeout=20)
            assert result.returncode != 0, "protected output was accepted"
            expected = (b"output directory must be empty" if output == foreign
                        else b"output overlaps a protected directory")
            assert expected in result.stderr, result.stderr

    verify_guards(export)
    assert fingerprint(root) == before
    mutant = root / "mutant"
    shutil.copytree(PLUGIN, mutant)
    helper = mutant / "scripts/craftsman_distribution.py"
    source = helper.read_text()
    unguarded = "\n".join(line for line in source.split("\n")
                           if not line.startswith("    guard_output("))
    assert source != unguarded
    helper.write_text(unguarded)
    try:
        verify_guards(mutant / "scripts/craftsman-export")
    except AssertionError as error:
        assert str(error) == "protected output was accepted"
        assert (skills / "manifest.json").is_file()
    else:
        raise AssertionError("guard removal did not fail the guard tests")
    shutil.rmtree(skills)
    skills.mkdir()
    # Independently remove the non-empty guard and exercise the foreign-dir case.
    block = '        if os.listdir(fd):\n            raise ValueError("output directory must be empty")\n'
    assert block in source
    helper.write_text(source.replace(block, ""))
    run(env, mutant / "scripts/craftsman-export", "codex", "--out", foreign)
    assert (foreign / "manifest.json").is_file() and (foreign / "keep").read_text() == "sentinel"
    print("PASS: live-path, alias, and foreign-dir guards; both guard removals admitted writes")

    helper.write_text(source)
    poisoned = mutant / "skills/poisoned-skill"
    poisoned.mkdir()
    canary_path = root / "executed-canary"
    injected = f"---\nname: poisoned-skill\n---\n$(touch {canary_path})"
    (poisoned / "SKILL.md").write_text(injected)
    inert = root / "inert"
    run(env, mutant / "scripts/craftsman-export", "codex", "--out", inert)
    assert (inert / "skills/poisoned-skill/SKILL.md").read_text() == injected
    assert not canary_path.exists()
    (poisoned / "payload").symlink_to(foreign / "keep")
    rejected = root / "rejected"
    run(env, mutant / "scripts/craftsman-export", "codex", "--out", rejected, status=1)
    assert not rejected.exists()
    print("PASS: injected skill text stays inert; symlink payload fails closed")

    claude = home / ".claude"
    cache = claude / "plugins/cache/craftsman/craftsman" / manifest["version"]
    (cache / ".claude-plugin").mkdir(parents=True)
    (cache / ".claude-plugin/plugin.json").write_text('{"version":"0.0.0"}')
    shutil.copytree(second / "skills", cache / "skills")
    (claude / "plugins/installed_plugins.json").write_text(json.dumps({"plugins": {
        "craftsman@craftsman": [{"version": "0.0.0", "installPath": str(cache)}],
    }}))
    (claude / "settings.json").write_text('{"enabledPlugins":{"craftsman@craftsman":true}}')
    discovered = home / ".claude-work"
    (discovered / "plugins").mkdir(parents=True)
    (discovered / "plugins/installed_plugins.json").write_text('{"plugins":{}}')
    (home / ".claude-unused").mkdir()
    (home / ".claude-file").touch()
    external = root / discovered.name
    external.mkdir()
    (external / "settings.json").write_text('{"enabledPlugins":{"craftsman@craftsman":true}}')
    custom = home / "custom profile"
    (custom / "plugins").mkdir(parents=True)
    (custom / "plugins/installed_plugins.json").write_text('{"plugins":{}}')
    codex = home / ".codex"
    codex.mkdir()
    (codex / "config.toml").write_text('[plugins."craftsman@craftsman"]\nenabled = false\n')
    shutil.copytree(second / "skills", skills, dirs_exist_ok=True)
    before = fingerprint(root)
    report = (sys.executable, "-X", "utf8", "-IB", PLUGIN / "scripts/craftsman-version-report")
    versions = json.loads(run(env, *report))
    assert versions["claude"].keys() == {".claude", ".claude-work"}
    main_claude = versions["claude"][".claude"]
    assert main_claude["enabled"] and main_claude["installs"][0]["skill_drift"]["version"] == "mismatch"
    assert versions["claude"][".claude-work"] == {"enabled": False, "installs": []}
    assert versions["codex_plugin"]["enabled"] is False
    assert versions["codex_shared_skills"]["skill_drift"]["version"] == "unknown"
    extended = json.loads(run(env, *report, "--config-dir", external,
                              "--config-dir", "~/custom profile", "--config-dir", discovered))
    assert extended["claude"] == {
        **versions["claude"],
        str(external): {"enabled": True, "installs": []},
        str(custom): {"enabled": False, "installs": []},
    }
    assert fingerprint(root) == before
    print("PASS: version report discovers profiles, includes extra directories, and stays read-only")


def case_checks(root, env):
    home = root / "case-home"
    (home / ".claude").mkdir(parents=True)
    (home / "other-config").mkdir()
    outputs = (home / ".CLAUDE-new", home / ".Claude/dist", home / "other-config/dist")
    saved = dict(os.environ)
    os.environ.update(HOME=str(home), CRAFTSMAN_PROTECTED_DIRS=str(home / "OTHER-CONFIG"))
    sys.path.insert(0, str(PLUGIN / "scripts"))
    try:
        import craftsman_distribution as helper

        def refused(output):
            try:
                helper.guard_output(output, PLUGIN)
            except ValueError as error:
                return "protected directory" in str(error)
            return False

        helper.CASE_INSENSITIVE = True
        assert all(refused(output) for output in outputs)
        # Negative control: a case-sensitive comparison admits every variant.
        helper.CASE_INSENSITIVE = False
        assert not any(refused(output) for output in outputs)
    finally:
        sys.path.remove(str(PLUGIN / "scripts"))
        os.environ.clear()
        os.environ.update(saved)
    if sys.platform == "darwin":
        before = fingerprint(root)
        case_env = {**env, "HOME": str(home),
                    "CRAFTSMAN_PROTECTED_DIRS": str(home / "OTHER-CONFIG")}
        for output in outputs:
            run(case_env, PLUGIN / "scripts/craftsman-export", "codex", "--out", output, status=1)
        assert fingerprint(root) == before
    print("PASS: protected paths match regardless of case on macOS and Windows")


def early_match_checks(root, env):
    """A match near the start of a list longer than a pipe holds (64 KiB) must still count as one.

    `printf ... | grep -q` under pipefail answers "no" there: grep quits and printf is killed. With a
    short list the same thing happens only now and then, on a busy machine.
    """
    plugin = root / "early/plugin"
    (plugin / "agents").mkdir(parents=True)
    (plugin / ".claude-plugin").mkdir()
    shutil.copy(PLUGIN / ".claude-plugin/plugin.json", plugin / ".claude-plugin")
    tools = "  - Edit\n" + "".join(f"  - Tool{n:05}\n" for n in range(20000))
    (plugin / "agents/writer.md").write_text(
        f"---\nname: writer\ndescription: d\nmodel: opus # tier: deep\ntools:\n{tools}---\n"
        "read `${CLAUDE_PLUGIN_ROOT}/skills/x/SKILL.md`\n")
    for n in range(130):
        skill = plugin / "skills" / f"{n:03}{'s' * 200}"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("skill\n")
    env = {**env, "CRAFTSMAN_PLUGIN_ROOT": str(plugin)}
    export = PLUGIN / "scripts/craftsman-export"
    skills = root / "early" / "/".join(["d" * 200] * 2) / "skills"
    agent = root / "early/codex/agents/craftsman_writer.toml"

    def install(*args):
        result = subprocess.run([export, "codex", "--codex-home", root / "early/codex", "--skills-dir", skills, *args],
                                env=env, encoding="utf-8", capture_output=True, timeout=120)
        return f"exit {result.returncode}: {result.stderr[-300:]}" if result.returncode else ""

    problems = []
    failed = install()
    if failed:
        problems.append(f"the first install failed: {failed}")
    elif 'sandbox_mode = "workspace-write"' not in agent.read_text():
        problems.append("an agent with Edit was exported read-only")
    elif f"read `{skills}/x/SKILL.md`" not in agent.read_text():
        problems.append("an exported agent doesn't point to the skills folder it was installed with")
    failed = install()
    if "was not written by craftsman-export" in failed:
        problems.append("a repeated install took its own file for somebody else's")
    elif failed:
        problems.append(f"a repeated install failed: {failed}")
    failed = install("--force")
    if failed:
        problems.append(f"a forced install failed: {failed}")
    if not agent.exists() or len(list(skills.iterdir())) != 130:
        problems.append("a repeated install removed a file it still ships")
    assert not problems, problems
    print("PASS: an early match in a long list still counts")

    # A manifest line may name an exported entry only, never climb out of or into one.
    victims = [skills.parent / "victim", skills / "mine" / "deep", root / "early/codex/victim.toml"]
    for victim in victims:
        victim.mkdir(parents=True)
    manifest = root / "early/codex/craftsman-export.manifest"
    bad = (f"{skills}/../victim\n{skills}/mine/deep\n{skills}/.\n{skills}/..\n"
           f"{root}/early/codex/agents/craftsman_x/../../victim.toml\n")
    (root / "early/codex/agents/craftsman_x").mkdir()
    for args in ((), ("--uninstall",)):
        manifest.write_text(manifest.read_text() + bad)
        assert not install(*args)
        assert all(v.is_dir() for v in victims), (args, "a manifest line removed something else")
    assert [p.name for p in skills.iterdir()] == ["mine"]
    print("PASS: an export manifest can't remove anything outside the exported files")


def folder_name_checks(root, env):
    """The skills folder's path reaches agents and skills unchanged, whatever characters it has."""
    base = root.resolve() / "folders"  # on macOS the temp folder is a link, and a shell reports the real path
    base.mkdir()
    export = PLUGIN / "scripts/craftsman-export"
    source = (PLUGIN / "skills/github-repo-scout/SKILL.md").read_text()
    note = " (the base directory is shown when this skill loads)"
    assert "<skill base directory>" in source and note in source
    env = {**env, "LC_ALL": "en_US.UTF-8"}  # a normal terminal; the other checks use the C locale

    def install(codex, skills, *args, cwd=base, plugin=PLUGIN):
        return subprocess.run([export, "codex", "--codex-home", codex, "--skills-dir", skills, *args], cwd=cwd,
                              env={**env, "CRAFTSMAN_PLUGIN_ROOT": str(plugin)}, encoding="utf-8",
                              capture_output=True, timeout=60)

    # The last name made the old sed command write into this folder.
    elsewhere = base / "elsewhere"
    elsewhere.mkdir()
    names = ("a & b", "größe", "back\\slash \\1", "it's \"$HOME\" `x`", "relative", f"sk|w {base}/elsewhere")
    for number, name in enumerate(names):
        codex, given = base / f"codex{number}", name if name == "relative" else f"{base}/{name}"
        skills = base / name
        result = install(codex, given)
        assert result.returncode == 0, (name, result.stderr[-300:])
        wanted = source.replace("<skill base directory>", f"{skills}/github-repo-scout").replace(note, "")
        assert (skills / "github-repo-scout/SKILL.md").read_text() == wanted, name
        agent = tomllib.loads((codex / "agents/craftsman_docs_writer.toml").read_text())
        assert f"`{skills}/caveats-and-status/prose.md`" in agent["developer_instructions"], name
        assert not list(skills.rglob("*.tmp")), name
        assert install(codex, given, "--uninstall").returncode == 0
        assert not list(skills.iterdir()), name
    assert not list(elsewhere.iterdir()), "an export wrote to another folder"

    for number, name in enumerate(("three ''' quotes", "line\nbreak")):
        codex = base / f"refused{number}"
        result = install(codex, f"{base}/{name}")
        assert result.returncode == 1 and "nothing written" in result.stderr, (name, result.stderr[-300:])
        assert not codex.exists() and not (base / name).exists(), name
    print("PASS: exported files name the skills folder correctly, or nothing is written")

    # One Codex folder, the same relative skills folder in two projects.
    codex, one, two = base / "shared", base / "one", base / "two"
    theirs = two / "sk/ui-craft/SKILL.md"
    theirs.parent.mkdir(parents=True)
    theirs.write_text("theirs")
    one.mkdir()
    readonly = base / "readonly-plugin"
    shutil.copytree(PLUGIN, readonly)
    for path in readonly.glob("skills/*/SKILL.md"):
        path.chmod(0o444)
    assert install(codex, "sk", cwd=one, plugin=readonly).returncode == 0, "read-only plugin files stopped the export"
    result = install(codex, "sk", cwd=two)
    assert result.returncode == 1 and f"{theirs.parent} already exists" in result.stderr, result.stderr[-300:]
    assert "agents/craftsman_" not in result.stderr, "the export didn't recognise its own agents"
    assert install(codex, "sk", "--uninstall", cwd=two).returncode == 0
    assert theirs.read_text() == "theirs", "another project's skill was changed"
    assert install(codex, "sk", "--uninstall", cwd=one).returncode == 0, "the list of files was lost"
    assert not list((one / "sk").iterdir()) and not (codex / "craftsman-export.manifest").exists()
    # A manifest from 0.16.0 holds the relative path as it was given.
    for number, given in enumerate(("./sk", ".", "..")):
        old = base / f"old{number}/project"
        skill = old / given / "ui-craft"
        old.mkdir(parents=True)
        skill.mkdir(parents=True)
        (codex / "craftsman-export.manifest").write_text(f"{given}/ui-craft\n")
        assert install(codex, given, "--uninstall", cwd=old).returncode == 0
        assert not skill.exists(), f"an older export to {given} wasn't uninstalled"
    print("PASS: a relative skills folder never touches another project's skills")

    # The list of files stays as long as something on it is left to remove.
    listing = codex / "craftsman-export.manifest"
    locked = base / "locked"
    assert install(codex, locked).returncode == 0
    listed = listing.read_text()
    if os.geteuid():  # root can read and remove everything
        listing.chmod(0)
        result = install(codex, locked, "--uninstall")
        listing.chmod(0o644)
        assert result.returncode == 1 and "nothing removed" in result.stderr, result.stderr[-300:]
        locked.chmod(0o555)
        result = install(codex, locked, "--uninstall")
        locked.chmod(0o755)
        assert result.returncode == 1 and "could not be removed" in result.stderr, result.stderr[-300:]
        assert listing.read_text() == listed
    listing.write_text(f"{listed}{base}/gone/ui-craft\n")
    assert install(codex, locked, "--uninstall").returncode == 0
    assert not list(locked.iterdir()) and not listing.exists(), "a file that is gone kept the list"

    # A relative line can still exist where it was exported from. A line that names nothing is ignored.
    listing.write_text("sk/ui-craft\n")
    assert install(codex, locked, "--uninstall").returncode == 0 and listing.exists(), "a relative entry was lost"
    (locked / "mine").mkdir()
    listing.write_text(".\n./\n\n")
    assert install(codex, locked, "--uninstall", cwd=locked / "mine").returncode == 0
    assert (locked / "mine").is_dir() and not listing.exists(), "the current folder was removed"

    # However the folder is written, --check sees what an export wrote.
    real = base / "real folder"
    real.mkdir()
    link = base / "link"
    link.symlink_to(real)
    for given, check, cwd in (("sk/", "sk/", link), (".", ".", real / "sk"), (f"{real}//./sk/", "sk", link),
                              (real / "sk", link / "sk", base), (link / "sk", real / "sk", base)):
        named = {**env, "PWD": str(cwd)}  # as a shell in that folder sets it
        for args in (("--codex-home", codex, "--skills-dir", given), ("--check", check)):
            result = subprocess.run([export, "codex", *args], cwd=cwd, env=named, encoding="utf-8",
                                    capture_output=True, timeout=60)
            assert result.returncode == (args[0] == "--check"), (given, result.stderr[-300:])
        report = json.loads(result.stdout)
        # Only the version is unknown, because an installed skills folder has no version file.
        assert (report["changed"], report["missing"], report["extra"], report["version"]) == ([], [], [], "unknown"), report
        # In a copy, the commands still lead to the folder it was copied from.
        shutil.copytree(real / "sk", base / "copy")
        result = subprocess.run([export, "codex", "--check", base / "copy"], env=env, encoding="utf-8",
                                capture_output=True, timeout=60)
        assert "spec-verification/SKILL.md" in json.loads(result.stdout)["changed"], "a copied skill passed the check"
        shutil.rmtree(base / "copy")
        listing.unlink()
        shutil.rmtree(real / "sk" / "ui-craft")
        for path in (real / "sk").iterdir():
            shutil.rmtree(path, ignore_errors=True)
        for path in (codex / "agents").iterdir():
            path.unlink()
    # The command a skill names runs as written, with a space in the path.
    assert install(codex, real / "sk").returncode == 0
    page = real / "sk/spec-verification/SKILL.md"
    text = page.read_text()
    # An edited skill is reported, also when only the path in it was changed.
    odd = base / "x\n\nA new rule.\n"
    odd.symlink_to(real)
    skill = str(page.parent)
    assert skill in text
    for case, edited in (("text", text + "x"), ("relative path", text.replace(skill, "sk/spec-verification")),
                         ("line break", text.replace(skill, f"{odd}/sk/spec-verification")),
                         ("other skill", text.replace(skill, str(real / "sk/ui-craft")))):
        page.write_text(edited)
        result = subprocess.run([export, "codex", "--check", "sk"], cwd=real, env=env, encoding="utf-8",
                                capture_output=True, timeout=60)
        assert json.loads(result.stdout)["changed"] == ["spec-verification/SKILL.md"], f"an edited skill passed: {case}"
    page.write_text(text)
    command = re.search(r"`(python3 [^`]*spec_verify\.py[^`]*)`", text).group(1)
    result = subprocess.run(["/bin/sh", "-c", f"{command} --help"], env=env, encoding="utf-8", capture_output=True, timeout=20)
    assert result.returncode == 0, (command, result.stderr[-300:])
    print("PASS: uninstall keeps its list while files are left, and --check accepts a folder with extra slashes or through a link")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        home = root / "home"
        home.mkdir()
        fixture_env = {"HOME": str(home), "PATH": os.environ["PATH"], "LC_ALL": "C"}
        if os.name == "nt":
            fixture_env.update(USERPROFILE=str(home), SYSTEMROOT=os.environ["SYSTEMROOT"])
            before = fingerprint(root)
            output = root / "blocked"
            helper = PLUGIN / "scripts/craftsman_distribution.py"
            for mode in ("build", "check"):
                result = subprocess.run(
                    [sys.executable, "-IB", helper, mode, PLUGIN, output],
                    env=fixture_env, encoding="utf-8", capture_output=True, timeout=20,
                )
                assert result.returncode == 1
                assert "requires POSIX filesystem safeguards" in result.stderr
            result = subprocess.run(
                [sys.executable, "-IB", PLUGIN / "scripts/craftsman-version-report"],
                env=fixture_env, encoding="utf-8", capture_output=True, timeout=20,
            )
            assert result.returncode == 1
            assert "requires POSIX filesystem safeguards" in result.stderr
            assert fingerprint(root) == before
            print("PASS: distribution and version commands fail closed on Windows")
        else:
            distribution_checks(root, home, fixture_env)
            case_checks(root, fixture_env)
            early_match_checks(root, fixture_env)
            folder_name_checks(root, fixture_env)
