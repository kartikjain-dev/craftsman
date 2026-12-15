import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
AUDIT = ROOT / "craftsman-plugin/skills/open-source-launch/scripts/audit.py"
ROUTER = ROOT / "craftsman-plugin/hooks/userpromptsubmit-task-router"

class LaunchTests(unittest.TestCase):
    def audit(self, root):
        out = subprocess.check_output([sys.executable, "-IB", str(AUDIT), str(root)], text=True)
        return out, {f["id"]: f for f in json.loads(out)["findings"]}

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
            self.assertEqual(self.audit(root)[1]["readme"]["status"], "unknown")

    def route(self, prompt):
        bash = os.environ.get("CRAFTSMAN_TEST_BASH", "bash")
        out = subprocess.check_output([bash, str(ROUTER)], input=json.dumps({"prompt": prompt}), text=True)
        return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""

    def test_launch_routing(self):
        for prompt in ("Promote this open-source repository", "How do I get more GitHub stars?",
                       "Set up GitHub Pages", "Improve repository discoverability", "Launch readiness audit"):
            with self.subTest(prompt=prompt):
                self.assertIn("craftsman:open-source-launch", self.route(prompt))

    def test_other_routes(self):
        for prompt in ("Run a security audit of GitHub Pages", "Deploy the backend", "Fix a GitHub Pages bug",
                       "Refactor GitHub Pages CSS", "GitHub Actions workflow failing for GitHub Pages",
                       "<task-notification>GitHub Pages</task-notification>", "Write unit tests"):
            with self.subTest(prompt=prompt):
                self.assertNotIn("craftsman:open-source-launch", self.route(prompt))
        self.assertIn("Security-shaped", self.route("Run a security audit of GitHub Pages"))

if __name__ == "__main__":
    unittest.main()
