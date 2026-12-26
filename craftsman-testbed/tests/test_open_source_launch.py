import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "craftsman-plugin"
SKILL = PLUGIN / "skills/open-source-launch"
AUDIT = SKILL / "scripts/audit.py"
ROUTER = PLUGIN / "hooks/userpromptsubmit-task-router"
BASH = os.environ.get("CRAFTSMAN_TEST_BASH") or shutil.which("bash") or "/bin/bash"
STATUSES = {"observed", "missing", "failed", "unknown", "not applicable"}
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
        out = subprocess.check_output([sys.executable, "-IB", str(AUDIT), str(root)], text=True)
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
        self.assertEqual(self.one("readme_install", {"README.md": "x" * (512 * 1024 + 1)})[0], "unknown")
        root = self.project({"README.md": "## Install\n"})
        os.chmod(root / "README.md", 0)
        try:
            (root / "README.md").read_bytes()
        except OSError:
            self.assertEqual(self.audit(root)[1]["readme_install"]["status"], "unknown")
        # An administrator or Windows can still read it, so there is nothing to check there.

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
        ):
            with self.subTest(text=text):
                self.assertEqual(self.one("readme_links", {
                    "README.md": text, "docs/a.md": "", "docs/with space.md": ""}), (status, lines))

    def test_readme_install_heading(self):
        for text, status in (("## Getting started", "observed"), ("Install\n-------", "observed"),
                             ("<h2>Quick start</h2>", "observed"), ("You can install it.", "missing"),
                             ("```\n# install\n```", "missing")):
            with self.subTest(text=text):
                self.assertEqual(self.one("readme_install", {"README.md": text})[0], status)

    def test_security_contact(self):
        for text, status in (("Write to security@example.com", "observed"),
                             ("Use private vulnerability reporting.", "observed"),
                             ("See https://example.com/report", "observed"),
                             ("<!-- a@example.com -->\nTell us about any problem.", "failed")):
            with self.subTest(text=text):
                self.assertEqual(self.one("security_contact", {"SECURITY.md": text})[0], status)

    def test_workflow_pins(self):
        for line, status in (("- uses: a/b@v4", "failed"), ("- uses: a/b@main", "failed"), ("- uses: a/b", "failed"),
                             ("- uses: a/b@%s" % SHA, "observed"), ('- uses: "a/b@%s" # v4' % SHA, "observed"),
                             ("- uses: ./.github/actions/x", "observed"), ("- uses: docker://alpine:3", "failed"),
                             ("- uses: docker://alpine@sha256:%s" % ("a" * 64), "observed"),
                             ("# - uses: a/b@v4", "observed")):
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
                ({market: entry(source={"source": "github", "repo": "a/b"})}, "observed"),
                ({market: "{"}, "failed"), ({market: "[]"}, "failed"), ({market: '{"name": "m"}'}, "failed"),
                ({".claude-plugin/plugin.json": good}, "observed"),
                ({".claude-plugin/plugin.json": "{}"}, "failed")):
            with self.subTest(files=files):
                self.assertEqual(self.one("plugin_manifest", files)[0], status)

    def test_site_metadata(self):
        def status(key, files):
            return self.one(key, files)[0]

        plain = {"docs/index.html": "<html><head></head></html>"}
        for key in ("site_canonical", "site_description", "site_social_image", "site_sitemap"):
            self.assertEqual(status(key, plain), "missing", key)
        # A theme or generator writes the head, so the source can't settle it.
        self.assertEqual(status("site_canonical", {"docs/index.md": "# Hi"}), "unknown")
        self.assertEqual(status("site_canonical", {"mkdocs.yml": "site_url: https://example.com\n"}), "observed")
        self.assertEqual(status("site_canonical", {"mkdocs.yml": "site_name: x\n"}), "missing")
        self.assertEqual(status("site_social_image", {"mkdocs.yml": "site_name: x\n"}), "unknown")
        seo = {"docs/_config.yml": "", "docs/_layouts/default.html": "<head>{% seo %}</head>"}
        self.assertEqual(status("site_canonical", seo), "observed")
        self.assertEqual(status("site_social_image", seo), "unknown")
        self.assertEqual(status("site_canonical", {"site/app.js": ""}), "unknown")

    def test_sitemap_and_robots(self):
        page = {"docs/index.html": "<html></html>"}
        for loc, status in (("/a", "failed"), ("https://example.com/a", "observed"), ("{{ site.url }}/a", "observed")):
            with self.subTest(loc=loc):
                self.assertEqual(self.one("site_sitemap", dict(page, **{"docs/sitemap.xml": "<loc>%s</loc>" % loc}))[0],
                                 status)
        for text, status in (("User-agent: *\nDisallow: /", "failed"), ("User-agent: *\nDisallow: /private", "observed"),
                             ("User-agent: Bad\nDisallow: /", "observed"), ("User-agent: *\nDisallow:", "observed")):
            with self.subTest(text=text):
                self.assertEqual(self.one("site_robots", dict(page, **{"docs/robots.txt": text}))[0], status)
        self.assertEqual(self.one("site_robots", page)[0], "not applicable")
        hidden = {"docs/index.html": '<html>\n<meta name="robots" content="noindex">'}
        self.assertEqual(self.one("site_robots", hidden), ("failed", ["docs/index.html:2"]))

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
