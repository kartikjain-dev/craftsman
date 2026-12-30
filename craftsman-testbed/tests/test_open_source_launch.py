import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "craftsman-plugin"
SKILL = PLUGIN / "skills/open-source-launch"
AUDIT = SKILL / "scripts/audit.py"
ROUTER = PLUGIN / "hooks/userpromptsubmit-task-router"
BASH = os.environ.get("CRAFTSMAN_TEST_BASH") or shutil.which("bash") or "/bin/bash"
STATUSES = {"observed", "missing", "failed", "unknown", "not applicable"}
LARGE = 512 * 1024 + 1
SHA = "0123456789abcdef0123456789abcdef01234567"

# Runs the audit with every network call, child process and write turned into an error.
GUARDED = """
import runpy, sys
def hook(event, args):
    if event.startswith(("socket.", "subprocess.", "os.system", "os.exec", "os.posix_spawn", "os.fork",
                         "os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.link", "os.symlink", "os.chmod")):
        raise SystemExit("not allowed: " + event)
    if event == "open" and isinstance(args[1], str) and set(args[1]) & set("wax+"):
        raise SystemExit("not allowed: write")
sys.argv = sys.argv[1:]
sys.addaudithook(hook)
runpy.run_path(sys.argv[0], run_name="__main__")
"""

COMPLETE = {
    "README.md": "# Demo\n\n## Install\n\nSee [the guide](docs/index.html), [license](LICENSE) and"
                 " [issues](../../issues).\n",
    "LICENSE": "MIT\n",
    "CONTRIBUTING.md": "# Contributing\n",
    "SECURITY.md": "# Security\n\nWrite to security@example.com.\n",
    "CHANGELOG.md": "# Changelog\n",
    ".github/ISSUE_TEMPLATE/bug.yml": "name: Bug\n",
    ".github/workflows/ci.yml": "jobs:\n  a:\n    steps:\n      - uses: actions/checkout@%s # v5\n"
                                "      - uses: ./local\n" % SHA,
    ".claude-plugin/marketplace.json": json.dumps(
        {"name": "demo", "plugins": [{"name": "demo", "source": "./plugin", "version": "1.0.0"}]}),
    "plugin/.claude-plugin/plugin.json": json.dumps({"name": "demo", "version": "1.0.0"}),
    "docs/index.html": '<html><head>\n<link rel="canonical" href="https://example.com/">\n'
                       '<meta name="description" content="Demo">\n'
                       '<meta property="og:image" content="https://example.com/a.png">\n</head></html>\n',
    "docs/sitemap.xml": "<urlset><url><loc>https://example.com/</loc></url></urlset>\n",
    "docs/robots.txt": "User-agent: *\nAllow: /\n",
}


class LaunchTests(unittest.TestCase):
    def audit(self, root):
        out = subprocess.check_output([sys.executable, "-IB", str(AUDIT), str(root)], text=True, timeout=60)
        return out, {f["id"]: f for f in json.loads(out)["findings"]}

    def project(self, files):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, text in files.items():
            path = Path(folder.name) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return Path(folder.name)

    def one(self, key, files):
        found = self.audit(self.project(files))[1][key]
        return found["status"], found["evidence"]

    def test_inventory_and_privacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("PRIVATE_SAMPLE_VALUE", encoding="utf-8")
            (root / ".github/workflows").mkdir(parents=True)
            out, findings = self.audit(root)
            self.assertEqual(findings["readme"]["status"], "observed")
            self.assertEqual(findings["license"]["status"], "missing")
            self.assertEqual(findings["ci_config"]["status"], "missing")
            self.assertEqual(findings["stars"]["status"], "unknown")
            self.assertNotIn("PRIVATE_SAMPLE_VALUE", out)
            self.assertNotIn(tmp, out)
            (root / ".github/workflows/ci.yml").write_text("name: ci", encoding="utf-8")
            self.assertEqual(self.audit(root)[1]["ci_config"]["status"], "observed")

    def test_symlink_not_followed(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as other:
            root = Path(tmp)
            target = Path(other) / "README.md"
            target.write_text("external", encoding="utf-8")
            try:
                (root / "README.md").symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks unavailable")
            findings = self.audit(root)[1]
            for key in ("readme", "readme_install", "readme_links"):
                self.assertEqual(findings[key]["status"], "unknown", key)

    def test_missing_project(self):
        findings = self.audit(self.project({}))[1]
        for key in ("readme", "license", "contributing", "security_policy", "changelog", "issue_templates",
                    "ci_config", "site_source"):
            self.assertEqual(findings[key]["status"], "missing", key)
            self.assertTrue(findings[key]["action"], key)
        # A check of something that isn't there is not a second problem.
        for key in ("readme_install", "readme_links", "security_contact", "workflow_pins", "plugin_manifest",
                    "site_canonical", "site_robots"):
            self.assertEqual(findings[key]["status"], "not applicable", key)

    def test_complete_project(self):
        findings = self.audit(self.project(COMPLETE))[1]
        local = {key: f["status"] for key, f in findings.items() if f["priority"] != "unassigned"}
        self.assertEqual(set(local.values()), {"observed"}, local)
        self.assertEqual(findings["readme_install"]["evidence"], ["README.md:3"])
        self.assertEqual(findings["site_canonical"]["evidence"], ["docs/index.html:2"])

    def test_private_project_leaks_nothing(self):
        sample = "PRIVATE_SAMPLE_VALUE"
        root = self.project({
            "README.md": "# %s\n\n## Install %s\n\n[a](%s/b.md)\n" % (sample, sample, sample),
            "SECURITY.md": "%s\n" % sample,
            ".github/workflows/ci.yml": "steps:\n  - uses: %s/action@v1\n" % sample,
            ".claude-plugin/marketplace.json": json.dumps(
                {"name": sample, "plugins": [{"name": sample, "source": "./" + sample}]}),
            "docs/index.html": '<link rel="canonical" href="https://%s/">' % sample,
            "docs/sitemap.xml": "<loc>%s</loc>" % sample,
        })
        out, findings = self.audit(root)
        for key in ("readme_links", "security_contact", "workflow_pins", "plugin_manifest", "site_sitemap"):
            self.assertEqual(findings[key]["status"], "failed", key)
        self.assertNotIn(sample, out)
        self.assertNotIn(str(root), out)
        # A local file can't show whether the repository is public.
        self.assertEqual(findings["visibility"]["status"], "unknown")

    def test_unavailable_project(self):
        gone = self.project({}) / "PRIVATE_SAMPLE_VALUE"
        run = subprocess.run([sys.executable, "-IB", str(AUDIT), str(gone)], capture_output=True, text=True)
        self.assertEqual((run.returncode, run.stdout, run.stderr),
                         (2, "", "Audit failed: directory unavailable.\n"))

    def test_large_or_unreadable_file_is_unknown(self):
        self.assertEqual(self.one("readme_install", {"README.md": "x" * LARGE})[0], "unknown")
        root = self.project({"README.md": "## Install\n"})
        os.chmod(root / "README.md", 0)
        try:
            (root / "README.md").read_bytes()
        except OSError:
            self.assertEqual(self.audit(root)[1]["readme_install"]["status"], "unknown")
        # An administrator or Windows can still read it, so there is nothing to check there.

    def test_closed_folder_is_unknown(self):
        # Since Python 3.14, Path.exists() says False for a file in a folder that can't be opened.
        site = ("site_canonical", "site_sitemap", "site_robots")
        for folder, keys in ((".github", ("ci_config", "workflow_pins", "security_contact")),
                             (".github/workflows", ("ci_config", "workflow_pins")), ("docs", site),
                             ("docs/_layouts", ("site_canonical", "site_robots")), ("plugin", ("plugin_manifest",)),
                             ("notes", ("readme_links",))):
            for mode in (0, 0o444):
                root = self.project({
                    "README.md": "[a](notes/deep/a.md)", "notes/deep/a.md": "", ".github/SECURITY.md": "a@example.com",
                    ".github/workflows/ci.yml": "- uses: a/b@v4", "docs/index.html": "<html></html>",
                    "docs/_layouts/default.html": '<meta name="robots" content="noindex">',
                    ".claude-plugin/marketplace.json": COMPLETE[".claude-plugin/marketplace.json"],
                    "plugin/.claude-plugin/plugin.json": "{broken"})
                os.chmod(root / folder, mode)
                self.addCleanup(os.chmod, root / folder, 0o755)
                try:
                    for path in (root / folder).iterdir():
                        os.lstat(path)
                except OSError:
                    found = self.audit(root)[1]
                    for key in keys:
                        self.assertEqual(found[key]["status"], "unknown", (folder, oct(mode), key))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs named pipes")
    def test_a_pipe_is_not_opened(self):
        root = self.project({})
        os.mkfifo(root / "README.md")  # opening it would wait for ever
        self.assertEqual(self.audit(root)[1]["readme"]["status"], "missing")

    def test_text_it_cannot_read_is_unknown(self):
        for key, path, text in (("readme_install", "README.md", "## Install"),
                                ("security_contact", "SECURITY.md", "a@example.com"),
                                ("workflow_pins", ".github/workflows/ci.yml", "- uses: a/b@v4"),
                                ("site_sitemap", "docs/sitemap.xml", "<loc>/a</loc>")):
            root = self.project({path: "", "docs/index.html": ""})
            (root / path).write_text(text, encoding="utf-16")
            self.assertEqual(self.audit(root)[1][key]["status"], "unknown", key)

    def test_one_unread_file_is_not_a_pass(self):
        flows = {".github/workflows/a.yml": "- uses: a/b@%s" % SHA, ".github/workflows/b.yml": "x" * LARGE}
        self.assertEqual(self.one("workflow_pins", flows)[0], "unknown")
        flows[".github/workflows/a.yml"] = "- uses: a/b@v4"
        self.assertEqual(self.one("workflow_pins", flows), ("failed", [".github/workflows/a.yml:1"]))
        many = {".github/workflows/%d.yml" % n: "name: x" for n in range(201)}
        self.assertEqual(self.one("workflow_pins", many)[0], "unknown")
        page, robots = {"docs/index.html": "<html></html>"}, {"docs/robots.txt": "User-agent: *\nAllow: /"}
        self.assertEqual(self.one("site_canonical", dict(page, **{"docs/b.html": "x" * LARGE}))[0], "unknown")
        self.assertEqual(self.one("site_sitemap", dict(page, **{"docs/_config.yml": "x" * LARGE}))[0], "unknown")
        for files in (dict(page, **{"docs/robots.txt": "x" * LARGE}), {"docs/index.html": "x" * LARGE},
                      dict(robots, **{"docs/index.html": "x" * LARGE}),
                      dict(page, **dict(robots, **{"docs/_layouts/default.html": "x" * LARGE}))):
            self.assertEqual(self.one("site_robots", files)[0], "unknown", sorted(files))

    def test_links_inside_the_project_are_not_followed(self):
        root = self.project({"README.md": "[a](b.md)", "a.md": "", "real.json": '{"name": "p"}',
                             ".claude-plugin/x": "", ".github/workflows/x": ""})
        try:
            (root / "b.md").symlink_to(root / "a.md")
            (root / ".claude-plugin/plugin.json").symlink_to(root / "real.json")
            (root / ".github/workflows/ci.yml").symlink_to(root / "a.md")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        findings = self.audit(root)[1]
        for key in ("readme_links", "plugin_manifest", "ci_config", "workflow_pins"):
            self.assertEqual(findings[key]["status"], "unknown", key)

    def test_long_lists_are_cut_and_say_so(self):
        found = self.audit(self.project({"README.md": "[a](none.md)\n" * 25}))[1]["readme_links"]
        self.assertEqual(len(found["evidence"]), 20)
        self.assertIn(" 5 more not listed.", found["caveat"])

    def test_a_folder_is_listed_once(self):
        files = {"solutions/%d.md" % n: "" for n in range(30)}
        files["README.md"] = "".join("[%d](solutions/%d.md)\n" % (n, n) for n in range(30))
        root = self.project(files)
        module = runpy.run_path(str(AUDIT))
        with mock.patch("os.listdir", wraps=os.listdir) as listing:
            found = {f["id"]: f["status"] for f in module["audit"](root)["findings"]}
        self.assertEqual(found["readme_links"], "observed")
        self.assertEqual([Path(call[0][0]).name for call in listing.call_args_list].count("solutions"), 1)

    def test_report_shape(self):
        for files in ({}, COMPLETE):
            out, findings = self.audit(self.project(files))
            report = json.loads(out)
            self.assertEqual((report["schema_version"], report["scope"], set(report)),
                             (2, "local-files", {"schema_version", "scope", "findings"}))
            self.assertEqual(len(findings), len(report["findings"]))
            for f in report["findings"]:
                self.assertEqual(set(f), {"id", "priority", "status", "impact", "effort", "action",
                                          "owner_approval", "evidence", "checked", "caveat"})
                self.assertIn(f["status"], STATUSES)
                self.assertFalse([v for v in f.values() if isinstance(v, (int, float)) and v not in (True, False)])
                if f["priority"] == "unassigned":
                    self.assertEqual((f["status"], f["evidence"]), ("unknown", []))

    def test_same_input_gives_same_output(self):
        root = self.project(COMPLETE)
        self.assertEqual(self.audit(root)[0], self.audit(root)[0])

    def test_no_network_process_or_write(self):
        root = self.project(COMPLETE)
        before = sorted((str(p), p.stat().st_mtime_ns) for p in root.rglob("*"))
        command = [sys.executable, "-IBc", GUARDED]
        run = subprocess.run(command + [str(AUDIT), str(root)], capture_output=True, text=True)
        self.assertEqual((run.returncode, run.stderr), (0, ""))
        self.assertEqual(run.stdout, self.audit(root)[0])
        self.assertEqual(before, sorted((str(p), p.stat().st_mtime_ns) for p in root.rglob("*")))
        # The guard itself works.
        for number, code in enumerate(("import socket; socket.socket()", "open('new.txt', 'w')",
                                       "import subprocess; subprocess.Popen(['x'])")):
            bad = self.project({"bad.py": code})
            run = subprocess.run(command + [str(bad / "bad.py")], capture_output=True, text=True, cwd=bad)
            self.assertIn("not allowed", run.stderr, number)

    def test_readme_links(self):
        for text, status, lines in (
                ("[a](docs/a.md)", "observed", ["README.md"]),
                ("[a](docs/a.md#part) [b](/docs/a.md?raw=1)", "observed", ["README.md"]),
                ("ok [a](docs/a.md)\n\n[b](docs/none.md)", "failed", ["README.md:3"]),
                ("[a](Docs/a.md)", "failed", ["README.md:1"]),
                ('<img src="docs/none.png">', "failed", ["README.md:1"]),
                ("[a]: docs/none.md", "failed", ["README.md:1"]),
                ("[a](<docs/with space.md>)", "observed", ["README.md"]),
                ("[a](docs/with%20space.md)", "observed", ["README.md"]),
                ("[a](../../issues) [b](#here) [c](https://example.com/x) [d](mailto:a@b.c)", "not applicable", []),
                ("```\n[a](none.md)\n```\n<!-- [b](none.md) -->\nUse `[c](none.md)`.", "not applicable", []),
                (r"[a](docs/a\.md) <a href='docs/a&#46;md'>b</a>", "observed", ["README.md"]),
                ("[a](docs/x&notes.md)", "observed", ["README.md"]),
                ("[Note]: some words, not a link", "not applicable", []), ("[Note]: don't", "failed", ["README.md:1"]),
                ("[Note]: don't do this", "not applicable", []), ("[a]: docs/a.md 'Title'", "observed", ["README.md"]),
        ):
            with self.subTest(text=text):
                self.assertEqual(self.one("readme_links", {
                    "README.md": text, "docs/a.md": "", "docs/with space.md": "", "docs/x&notes.md": ""}), (status, lines))

    def test_readme_install_heading(self):
        for text, status in (("## Getting started", "observed"), ("Install\n-------", "observed"),
                             ("<h2>Quick start</h2>", "observed"), ("## Build and run", "observed"),
                             ("## Downloads", "observed"), ("## Compiling from source", "observed"),
                             ("## 安装说明", "observed"), ("## Downloaded data", "missing"),
                             ("## Running the tests", "missing"), ("You can install it.", "missing"),
                             ("```\n# install\n```", "missing")):
            with self.subTest(text=text):
                self.assertEqual(self.one("readme_install", {"README.md": text})[0], status)

    def test_security_contact(self):
        for text, status in (("Write to security@example.com", "observed"),
                             ("Use private vulnerability reporting.", "observed"),
                             ("See https://example.com/report", "observed"),
                             ("Mail security [at] example [dot] com", "observed"),
                             ("Open the **Security** tab.", "observed"),
                             ('Use the "Report a vulnerability" button.', "observed"),
                             ("Please open a private security advisory on GitHub.", "observed"),
                             ("Use GitHub's private vulnerability\nreporting feature.", "observed"),
                             ("Use the [Security](../../security) page.", "observed"),
                             ("We take reports through GitHub security advisories.", "observed"),
                             ("Contact the maintainers privately via GitHub Security Advisories.", "observed"),
                             ("Report it by opening a draft security advisory.", "observed"),
                             ("Submit a security advisory.", "observed"),
                             ("Report it by filing a security advisory.", "observed"),
                             ("Report it by creating a security advisory.", "observed"),
                             ("Submit your findings through GitHub security advisories.", "observed"),
                             ("Please disclose problems through GitHub security advisories.", "observed"),
                             ("We disclose fixed issues through GitHub security advisories.", "unknown"),
                             ("Do not use security advisories.", "unknown"),
                             ("Please don't open a security advisory.", "unknown"),
                             ("Please don’t open a security advisory.", "unknown"),
                             ("Fixes are announced via security advisories.", "unknown"),
                             ("Vulnerability fixes are published via GitHub Security Advisories.", "unknown"),
                             ("This is because security\nadvisories matter.", "unknown"),
                             ("See [our docs](docs/security).", "failed"),
                             ("Report a vulnerability to us. We publish a security advisory later.", "unknown"),
                             ("<!-- a@example.com -->\nTell us about any problem.", "failed")):
            with self.subTest(text=text):
                self.assertEqual(self.one("security_contact", {"SECURITY.md": text})[0], status)

    def test_workflow_pins(self):
        for line, status in (("- uses: a/b@v4", "failed"), ("- uses: a/b@main", "failed"), ("- uses: a/b", "failed"),
                             ("- uses: a/b@%s" % SHA, "observed"), ('- uses: "a/b@%s" # v4' % SHA, "observed"),
                             ("- uses: ./.github/actions/x", "observed"), ("- uses: docker://alpine:3", "failed"),
                             ("- uses: docker://alpine@sha256:%s" % ("a" * 64), "observed"),
                             ("# - uses: a/b@v4", "observed"), ("# was pinned, uses: a/b@v4", "observed"),
                             ("- uses: &co a/b@%s\n  - uses: *co" % SHA, "observed"), ("- uses: &co a/b@v4", "failed"),
                             ('- {name: "Fix #1 #2", uses: a/b@v4}', "failed"), ("- - uses: a/b@v4", "failed"),
                             ('- uses: "a/b@v4"', "failed"), ("- run: don't # it's, uses: a/b@v4", "observed"),
                             ("- run: |\n      - uses: a/b@v4\n\n      x", "observed"),
                             ("- run: |  # note\n      echo\n    uses: a/b@v4", "failed"),
                             ("- run: >-\n      echo\n  - uses: a/b@v4", "failed")):
            with self.subTest(line=line):
                self.assertEqual(self.one("workflow_pins", {".github/workflows/ci.yml": "steps:\n  " + line})[0], status)
        self.assertEqual(self.one("workflow_pins", {".github/workflows/ci.yml": "x:\n  - uses: a/b@v4"})[1],
                         [".github/workflows/ci.yml:2"])

    def test_plugin_manifest(self):
        market, plugin = ".claude-plugin/marketplace.json", "p/.claude-plugin/plugin.json"

        def entry(**extra):
            return json.dumps({"name": "m", "plugins": [dict({"name": "p", "source": "./p"}, **extra)]})

        good = json.dumps({"name": "p", "version": "1.0.0"})
        for files, status in (
                ({market: entry(version="1.0.0"), plugin: good}, "observed"),
                ({market: entry(version="2.0.0"), plugin: good}, "failed"),
                ({market: entry()}, "failed"),
                ({market: entry(), "p/a": ""}, "observed"),
                ({market: entry(), plugin: "{ not json"}, "failed"), ({market: entry(), plugin: "[]"}, "failed"),
                ({market: entry(), plugin: "{}"}, "failed"), ({market: entry(), plugin: " " * LARGE}, "unknown"),
                ({market: entry(source="p"), plugin: good}, "unknown"), ({market: entry(source="./p"), "p": ""}, "failed"),
                ({market: json.dumps({"name": "m", "metadata": {"pluginRoot": "./x"}, "plugins": [
                    {"name": "p", "source": "./p"}]}), plugin: good}, "unknown"),
                ({market: entry(), plugin: good, ".claude-plugin/plugin.json": " " * LARGE}, "unknown"),
                ({market: entry(source={"source": "github", "repo": "a/b"})}, "observed"),
                ({market: "{"}, "failed"), ({market: "[]"}, "failed"), ({market: '{"name": "m"}'}, "failed"),
                ({".claude-plugin/plugin.json": good}, "observed"),
                ({".claude-plugin/plugin.json": "{}"}, "failed")):
            with self.subTest(files=files):
                self.assertEqual(self.one("plugin_manifest", files)[0], status)

    def test_plugin_source_stays_in_the_repository(self):
        market, plugin = "repo/.claude-plugin/marketplace.json", "other/.claude-plugin/plugin.json"
        for source in ("./x#/../../other", "./x?/../../other", "./x/../../other", "./x/../x"):
            with self.subTest(source=source):
                root = self.project({
                    market: json.dumps({"name": "m", "plugins": [{"name": "p", "source": source, "version": "1.0.0"}]}),
                    "repo/x/.claude-plugin/plugin.json": json.dumps({"name": "p", "version": "1.0.0"}),
                    "repo/x#/a": "", plugin: json.dumps({"version": "2.0.0"})})
                if os.name != "nt":  # a name Windows doesn't allow
                    (root / "repo/x?").mkdir()
                found = self.audit(root / "repo")[1]["plugin_manifest"]
                self.assertEqual((found["status"], found["evidence"]), (
                    "failed", [".claude-plugin/marketplace.json: plugins[0] source contains .."]))

    def test_plugin_source_is_a_path(self):
        market = ".claude-plugin/marketplace.json"
        for folder in ("c#", "a%20b", "a&amp;b"):
            files = {market: json.dumps({"name": "m", "plugins": [{"name": "p", "source": "./" + folder}]})}
            with self.subTest(folder=folder):
                self.assertEqual(self.one("plugin_manifest", files)[0], "failed")
                files[folder + "/.claude-plugin/plugin.json"] = json.dumps({"name": "p"})
                self.assertEqual(self.one("plugin_manifest", files)[0], "observed")
        broken = json.dumps({"name": "m", "plugins": [{"name": "p", "source": "./\ud800"}]})
        self.assertEqual(self.one("plugin_manifest", {market: broken})[0], "failed")

    def test_windows_folder_link_is_not_followed(self):
        kind = runpy.run_path(str(AUDIT))["kind"]
        folder = mock.Mock(st_mode=0o040755, st_reparse_tag=0)
        with mock.patch("os.lstat", return_value=folder):
            self.assertEqual(kind("docs"), "folder")
            folder.st_reparse_tag = 0xA0000003
            self.assertEqual(kind("docs"), "unknown")

    def test_long_plugin_list_is_not_read_whole(self):
        entries = [{"name": "p", "source": "./p"}] * 201 + [{"name": "p", "source": "./none"}]
        files = {".claude-plugin/marketplace.json": json.dumps({"name": "m", "plugins": entries}),
                 "p/.claude-plugin/plugin.json": json.dumps({"name": "p"})}
        self.assertEqual(self.one("plugin_manifest", files)[0], "unknown")

    def test_one_audit_reads_a_limited_total(self):
        flow = ("- uses: a/b@%s # " % SHA).ljust(LARGE - 1, "x")  # the most that one file may have; no line end, Windows adds a byte
        root = self.project({".github/workflows/%02d.yml" % n: flow for n in range(33)})
        self.assertEqual(self.audit(root)[1]["workflow_pins"]["status"], "unknown")
        (root / ".github/workflows/32.yml").unlink()
        audit = runpy.run_path(str(AUDIT))["audit"]
        for _ in range(2):  # each audit starts to count again
            self.assertEqual({f["id"]: f["status"] for f in audit(root)["findings"]}["workflow_pins"], "observed")

    def test_site_metadata(self):
        def status(key, files):
            return self.one(key, files)[0]

        plain = {"docs/index.html": "<html><head></head></html>"}
        for key in ("site_canonical", "site_description", "site_social_image", "site_sitemap"):
            self.assertEqual(status(key, plain), "missing", key)
        # A theme or generator writes the head, so the source can't settle it.
        self.assertEqual(status("site_canonical", {"docs/index.md": "# Hi"}), "unknown")
        self.assertEqual(status("site_canonical", {"mkdocs.yml": "site_url: https://example.com\n"}), "observed")
        for text in ("site_name: x\n", 'site_url: ""\n', "site_url: # todo\n"):
            self.assertEqual(status("site_canonical", {"mkdocs.yml": text}), "missing", text)
        self.assertEqual(status("site_social_image", {"mkdocs.yml": "site_name: x\n"}), "unknown")
        seo = {"docs/_config.yml": "", "docs/_layouts/default.html": "<head>{% seo %}</head>"}
        self.assertEqual(status("site_canonical", seo), "observed")
        self.assertEqual(status("site_social_image", seo), "unknown")
        self.assertEqual(status("site_canonical", {"site/app.js": ""}), "unknown")
        self.assertEqual(status("site_sitemap", {"mkdocs.yml": "site_name: x\n"}), "unknown")
        hidden = {"docs/index.html": "<!--\n" + COMPLETE["docs/index.html"] + "-->"}
        for key in ("site_canonical", "site_description", "site_social_image"):
            self.assertEqual(status(key, hidden), "missing", key)

    def test_sitemap_and_robots(self):
        page = {"docs/index.html": "<html></html>"}
        good = "<loc>https://example.com/a</loc>"
        for text, status, lines in (
                ("<loc>/a</loc>", "failed", [1]), (good, "observed", []), ("<loc>{{ site.url }}/a</loc>", "observed", []),
                ("<loc><![CDATA[https://example.com/a]]></loc>", "observed", []),
                (good + "\n<!-- <loc>/a</loc>\n-->\n<loc>/b</loc>\n<loc>/c</loc>", "failed", [4, 5]),
                ("---\nexample: <loc>/a</loc>\n---\n<loc>/b</loc>", "failed", [4]),
                ("---\nlayout: {}\n---\n", "failed", []), ("---\n<loc>/b</loc>", "failed", [2]),
                ("<loc>/a</loc>\n---\n", "failed", [1]),
                ("{% comment %}\n<loc>/a</loc>\n{% endcomment %}\n" + good, "observed", []),
                ("", "failed", []), ("{% include urls.xml %}", "unknown", None)):
            with self.subTest(text=text):
                path = "docs/sitemap.xml"
                evidence = [] if lines is None else ["%s:%d" % (path, n) for n in lines] or [path]
                self.assertEqual(self.one("site_sitemap", dict(page, **{path: text})), (status, evidence))
        for config, status in (("plugins:\n  - jekyll-sitemap\n", "observed"), ("# - jekyll-sitemap\n", "missing")):
            self.assertEqual(self.one("site_sitemap", dict(page, **{"docs/_config.yml": config}))[0], status, config)
        for text, status in (("User-agent: *\nDisallow: /", "failed"), ("User-agent: *\nDisallow: /private", "observed"),
                             ("User-agent: Googlebot\nDisallow: /", "failed"), ("User-agent: *\nDisallow: *", "failed"),
                             ("User-agent: *\n{% if draft %}\nDisallow: /\n{% endif %}", "unknown"),
                             ("User-agent: Bad\nDisallow: /", "observed"), ("User-agent: *\nDisallow:", "observed"),
                             ("User-agent: *\nUser-agent: Bad\nDisallow: /", "failed"),
                             ("User-agent: *\nDisallow: /\nAllow: /", "unknown"),
                             ("User-agent: *\nDisallow: /\nAllow: /docs/", "unknown"),
                             ("User-agent: Good\nDisallow:\n\nUser-agent: *\nDisallow: /", "unknown"),
                             ("User-agent: Good\nDisallow: /x\n\nUser-agent: *\nDisallow: /", "unknown"),
                             ("User-agent: Bad\nDisallow: /\n\nUser-agent: *\nDisallow: /", "failed")):
            with self.subTest(text=text):
                self.assertEqual(self.one("site_robots", dict(page, **{"docs/robots.txt": text}))[0], status)
        self.assertEqual(self.one("site_robots", page)[0], "not applicable")
        hidden = {"docs/index.html": '<html>\n<meta name="robots" content="noindex">'}
        self.assertEqual(self.one("site_robots", hidden), ("failed", ["docs/index.html:2"]))
        tag = '<meta name="robots" content="noindex">'
        for text, status in (("<!-- %s -->" % tag, "not applicable"), ("{%% if draft %%}%s{%% endif %%}" % tag, "unknown"),
                             ('<meta name="description" content="how noindex works">', "not applicable"),
                             ('<meta name="robots" content="none">', "failed"),
                             ('<meta name="robots" content="max-image-preview:none">', "not applicable"),
                             ('<meta name="robots" content="{{ page.robots }}">', "unknown"),
                             ('<meta name="robots" content="{{ page.robots }}">\n' + tag, "failed"),
                             ('<meta name="googlebot-news" content="noindex">', "not applicable"),
                             ('<meta content="noindex" name="googlebot">', "failed")):
            with self.subTest(text=text):
                self.assertEqual(self.one("site_robots", {"docs/index.html": text})[0], status)

    def test_layouts_and_includes_are_followed(self):
        tag = '<meta name="robots" content="noindex">'
        base = {"docs/_config.yml": "", "docs/robots.txt": "User-agent: *\nAllow: /"}
        layout, head = "docs/_layouts/default.html", "docs/_includes/head.html"
        use, home = "<html>{%- include head.html -%}</html>", "---\nlayout: home\n---\n"
        for files, robots_status, canonical in (
                ({layout: use, head: "<title>x</title>"}, "observed", "missing"),
                ({layout: use, head: '<link rel="canonical">'}, "observed", "observed"),
                ({layout: use, head: tag}, "unknown", "missing"),
                ({layout: "<html>{% include_cached head.html %}</html>", head: tag}, "unknown", "missing"),
                ({layout: "<html>{% include_relative head.html %}</html>"}, "unknown", "unknown"),
                ({layout: use, head: "x" * LARGE}, "unknown", "unknown"),
                ({layout: use}, "unknown", "unknown"),  # the theme has it
                ({layout: "<html>{% include {{ page.head }} %}</html>"}, "unknown", "unknown"),
                ({layout: "<html>{% include ../robots.txt %}</html>", head: ""}, "unknown", "unknown"),
                ({layout: "<html>\nlayout: base\n</html>"}, "observed", "missing"),
                ({layout: "<html>{% include b.svg %}</html>", "docs/_includes/b.svg": "<!-- " + tag + " -->"},
                 "observed", "missing"),
                ({layout: "<html>{% include a/b.html %}</html>", "docs/_includes/a/b.html": tag}, "unknown", "missing"),
                ({layout: use, head: "{% include b.svg %}", "docs/_includes/b.svg": ""}, "observed", "missing"),
                ({layout: use, head: "{% include head.html %}"}, "observed", "missing"),
                ({layout: "{% comment %}\n" + use + tag + "\n{% endcomment %}"}, "observed", "missing"),
                ({layout: "{% comment %}<!-- a -->" + tag + "{% endcomment %}<html></html>"}, "observed", "missing"),
                ({layout: "<!-- {% comment %}-->{% endcomment %}" + tag + " --><html></html>"}, "observed", "missing"),
                ({layout: "{% comment %}" + tag}, "unknown", "missing"),
                ({layout: "{% comment %}" + tag + "{% comment %}{% endcomment %}"}, "observed", "missing"),
                ({layout: "{% endcomment %}{% comment %}" + tag + "{% endcomment %}"}, "observed", "missing"),
                ({layout: "<html>{% include head.md %}</html>", "docs/_includes/head.md": '<link rel="canonical">'},
                 "observed", "observed"),
                ({layout: "<html></html>", head: tag}, "observed", "missing"),  # nothing uses it
                ({layout: "<html></html>", "docs/index.md": home, "docs/_layouts/home.html": tag}, "failed", "missing"),
                ({layout: "<html></html>", "docs/index.markdown": home}, "unknown", "unknown"),
                ({layout: "<html></html>", "docs/README.md": home}, "unknown", "unknown"),
                ({layout: "<html></html>", "docs/README.md": home, "docs/index.md": ""}, "observed", "missing"),
                ({layout: "<html></html>", "docs/README.md": home, "docs/_layouts/home.html": tag}, "failed", "missing"),
                ({layout: "<html></html>", "docs/index.md": "---\nlayout : home\n---\n"}, "unknown", "unknown"),
                ({layout: "<html></html>", "docs/index.md": "---\n\"layout\": home\n---\n"}, "unknown", "unknown"),
                ({layout: "<html></html>", "docs/index.md": home, "docs/_layouts/home.html": use}, "unknown", "unknown"),
                ({layout: "<html></html>", "docs/index.md": "```\n" + tag + '<link rel="canonical">\n```'},
                 "unknown", "missing"),
                ({layout: "<html></html>", "docs/index.md": "x" * LARGE}, "unknown", "unknown"),
                ({layout: "---\nlayout: base\n---\n<p>"}, "unknown", "unknown"),
                ({layout: "---\nlayout: base\n---\n<p>", "docs/_layouts/base.html": tag}, "failed", "missing"),
                ({"docs/index.html": "---\nlayout: home\n---\n"}, "unknown", "unknown"),
                ({"docs/index.html": "---\nlayout: null\n---\n<html></html>"}, "observed", "unknown"),
                ({"docs/index.html": "---\nlayout: default\n---\n", layout: "<html></html>"}, "observed", "missing")):
            with self.subTest(files=str(files)[:200]):
                root = self.project(dict(base, **files))
                found = self.audit(root)[1]
                self.assertEqual((found["site_robots"]["status"], found["site_canonical"]["status"]),
                                 (robots_status, canonical))
        self.assertEqual(self.one("site_robots", {"docs/_config.yml": "", layout: use, head: "\n" + tag}),
                         ("unknown", [head + ":2"]))
        self.assertEqual(self.one("site_robots", {"docs/_config.yml": "", layout: "{% comment %}\nx\n{% endcomment %}\n" + tag}),
                         ("failed", [layout + ":4"]))
        self.assertEqual(self.one("site_robots", {"docs/index.markdown": tag}), ("unknown", ["docs/index.markdown:1"]))
        many = {"docs/_includes/%d.html" % n: "{%% include %d.html %%}" % (n + 1) for n in range(250)}
        many["docs/_includes/249.html"] = ""
        self.assertEqual(self.one("site_robots", dict(many, **dict(base, **{layout: "{% include 0.html %}"})))[0], "unknown")

    def route(self, prompt):
        run = subprocess.run([BASH, str(ROUTER)], input=json.dumps({"prompt": prompt}), capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        return "Discovery" in run.stdout

    def test_launch_prompts_are_not_feature_work(self):
        for prompt in ("Audit the launch readiness of this project", "Create a GitHub Pages site for this repo",
                       "Add this to a plugin directory", "How do we get more GitHub stars?",
                       "Plan the open-source launch", "Improve repository discoverability"):
            with self.subTest(prompt=prompt):
                self.assertFalse(self.route(prompt))

    def test_other_prompts_keep_their_route(self):
        self.assertTrue(self.route("Add CSV export to the reports page"))
        self.assertTrue(self.route("Create a screen that lists stars in the night sky"))
        # A bug that also asks for something new still gets the discovery note.
        self.assertTrue(self.route("Fix the crash on the GitHub Pages site and add a search box"))
        # Security comes before launch and before feature work.
        self.assertFalse(self.route("Run a security audit before the open-source launch and add a report"))
        self.assertFalse(self.route("CI is red on the GitHub Pages workflow"))

    def test_command_and_orchestrator_agree_on_routing(self):
        command = (PLUGIN / "commands/launch.md").read_text(encoding="utf-8")
        for mode in ("audit", "website", "seo", "competitors", "distribute", "evidence", "growth", "status"):
            self.assertIn(mode, command)
        self.assertIn("Default mode is audit", command)
        orchestrator = (PLUGIN / "agents/orchestrator.md").read_text(encoding="utf-8")
        row = next(line for line in orchestrator.splitlines() if '"open-source launch"' in line)
        self.assertIn("`launch`", row)
        self.assertIn("Explicit security, broken CI, bug fixes and normal deployments retain", orchestrator)

    def test_skill_describes_the_report(self):
        skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        for status in STATUSES:
            self.assertIn(status, skill)
        for reference in ("pages.md", "distribution.md", "ledger.md", "tools.md"):
            self.assertIn("(%s)" % reference, skill)
            self.assertTrue((SKILL / reference).is_file(), reference)


if __name__ == "__main__":
    unittest.main()
